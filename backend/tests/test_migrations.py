import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import run_alembic

USER_INSERT = text(
    "INSERT INTO users (id, email, full_name, hashed_password) "
    "VALUES (gen_random_uuid(), :email, 'T', 'x')"
)


async def test_upgrade_succeeds_on_empty_database(engine: AsyncEngine) -> None:
    await asyncio.to_thread(run_alembic, "downgrade", "base")
    async with engine.connect() as connection:
        tables = await connection.run_sync(lambda c: inspect(c).get_table_names())
        assert {"users", "roles", "user_roles"}.isdisjoint(tables)
    await asyncio.to_thread(run_alembic, "upgrade", "head")
    async with engine.connect() as connection:
        tables = await connection.run_sync(lambda c: inspect(c).get_table_names())
    assert {"users", "roles", "user_roles"} <= set(tables)


async def test_downgrade_keeps_vector_extension_and_is_repeatable(
    engine: AsyncEngine,
) -> None:
    await asyncio.to_thread(run_alembic, "downgrade", "base")
    async with engine.connect() as connection:
        extension = await connection.scalar(
            text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
        )
        roles = await connection.run_sync(lambda c: inspect(c).get_table_names())
    assert extension == 1  # may pre-exist: downgrade must not drop it
    assert {"users", "roles", "user_roles"}.isdisjoint(roles)
    await asyncio.to_thread(run_alembic, "upgrade", "head")


async def test_roles_are_seeded_and_seeding_is_idempotent(engine: AsyncEngine) -> None:
    await asyncio.to_thread(run_alembic, "upgrade", "head")  # already at head: no-op
    async with engine.connect() as connection:
        names = (
            (await connection.execute(text("SELECT name FROM roles ORDER BY name")))
            .scalars()
            .all()
        )
    assert names == ["ADMIN", "BUYER", "SELLER"]


async def test_unique_email_constraint_is_enforced(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "dup@example.com"})
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(USER_INSERT, {"email": "dup@example.com"})


async def test_duplicate_user_role_assignment_is_prevented(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "role@example.com"})
    assign = text(
        "INSERT INTO user_roles (user_id, role_id) "
        "SELECT u.id, r.id FROM users u, roles r WHERE u.email = 'role@example.com' AND r.name = 'BUYER'"
    )
    async with engine.begin() as connection:
        await connection.execute(assign)
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(assign)


async def test_user_can_hold_multiple_roles(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "multi@example.com"})
        await connection.execute(
            text(
                "INSERT INTO user_roles (user_id, role_id) SELECT u.id, r.id FROM users u, roles r "
                "WHERE u.email = 'multi@example.com' AND r.name IN ('BUYER', 'SELLER')"
            )
        )
        count = await connection.scalar(text("SELECT count(*) FROM user_roles"))
    assert count == 2


async def test_pgvector_extension_is_available(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        installed = await connection.scalar(
            text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
        )
        distance = await connection.scalar(
            text("SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector")
        )
    assert installed == 1
    assert distance == 1.0


async def test_catalogue_downgrade_removes_only_catalogue_objects(
    engine: AsyncEngine,
) -> None:
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "keep@example.com"})
    await asyncio.to_thread(run_alembic, "downgrade", "0001")
    async with engine.connect() as connection:
        tables = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
        users = await connection.scalar(text("SELECT count(*) FROM users"))
        roles = await connection.scalar(text("SELECT count(*) FROM roles"))
        vector = await connection.scalar(
            text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
        )
    assert {"categories", "products", "product_images"}.isdisjoint(tables)
    assert {"users", "roles", "user_roles"} <= tables
    assert (users, roles, vector) == (1, 3, 1)  # auth data and pgvector untouched
    await asyncio.to_thread(run_alembic, "upgrade", "head")


async def test_database_rejects_inconsistent_products(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "db@example.com"})
        await connection.execute(
            text(
                "INSERT INTO categories (id, name, slug) VALUES (gen_random_uuid(), 'C', 'c')"
            )
        )
    insert = text(
        "INSERT INTO products (id, seller_id, category_id, title, slug, description,"
        " listing_type, price, starting_price, stock, auction_start_at, auction_end_at)"
        " SELECT gen_random_uuid(), u.id, c.id, 't', :slug, 'd', :type, :price, :start,"
        " :stock, :s_at, :e_at FROM users u, categories c"
    )
    ok = {
        "type": "FIXED_PRICE",
        "price": 5,
        "start": None,
        "stock": 1,
        "s_at": None,
        "e_at": None,
    }
    bad_rows = [
        {"slug": "a", "price": 0},  # non-positive price
        {"slug": "b", "price": None},  # fixed price without price
        {"slug": "c", "start": 3},  # fixed price with starting price
        {"slug": "d", "stock": -1},
        {"slug": "e", "type": "BARTER"},
        {
            "slug": "f",
            "type": "AUCTION",
            "price": None,
        },  # auction without start price/dates
        {
            "slug": "g",
            "type": "AUCTION",
            "price": None,
            "start": 3,
            "s_at": datetime(2030, 1, 2, tzinfo=UTC),
            "e_at": datetime(2030, 1, 1, tzinfo=UTC),
        },
    ]
    for row in bad_rows:
        with pytest.raises(IntegrityError):
            async with engine.begin() as connection:
                await connection.execute(insert, ok | row)
    async with engine.begin() as connection:
        await connection.execute(insert, ok | {"slug": "fine"})  # a valid row works


async def test_auction_migration_backfills_and_downgrades_cleanly(
    engine: AsyncEngine,
) -> None:
    """0002 -> 0003: existing auction products get an auction row; downgrade removes
    only the auction objects and leaves products, users, roles and pgvector intact."""
    await asyncio.to_thread(run_alembic, "downgrade", "0002")
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "m@example.com"})
        await connection.execute(
            text(
                "INSERT INTO categories (id, name, slug) VALUES (gen_random_uuid(), 'C', 'c')"
            )
        )
        insert = text(
            "INSERT INTO products (id, seller_id, category_id, title, slug, description,"
            " listing_type, price, starting_price, stock, auction_start_at, auction_end_at)"
            " SELECT gen_random_uuid(), u.id, c.id, :t, :t, 'd', :type, :price, :start, 1,"
            " now() + (:s || ' hours')::interval, now() + (:e || ' hours')::interval"
            " FROM users u, categories c"
        )
        for title, s, e in (
            ("future", "2", "4"),
            ("live", "-2", "4"),
            ("over", "-4", "-2"),
        ):
            await connection.execute(
                insert,
                {
                    "t": title,
                    "type": "AUCTION",
                    "price": None,
                    "start": 50,
                    "s": s,
                    "e": e,
                },
            )
        await connection.execute(
            text(
                "INSERT INTO products (id, seller_id, category_id, title, slug, description,"
                " listing_type, price, stock) SELECT gen_random_uuid(), u.id, c.id, 'fixed',"
                " 'fixed', 'd', 'FIXED_PRICE', 5, 1 FROM users u, categories c"
            )
        )
    await asyncio.to_thread(run_alembic, "upgrade", "head")
    async with engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT p.title, a.status, a.current_price, a.bid_count FROM auctions a"
                    " JOIN products p ON p.id = a.product_id ORDER BY p.title"
                )
            )
        ).all()
        currency = await connection.scalar(
            text("SELECT DISTINCT currency FROM products")
        )
    assert [(r[0], r[1], str(r[2]), r[3]) for r in rows] == [
        ("future", "SCHEDULED", "50.00", 0),
        ("live", "LIVE", "50.00", 0),
        ("over", "ENDED", "50.00", 0),  # never auto-settled by the migration
    ]
    assert currency == "INR"
    await asyncio.to_thread(run_alembic, "downgrade", "0002")
    async with engine.connect() as connection:
        tables = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
        products = await connection.scalar(text("SELECT count(*) FROM products"))
        users = await connection.scalar(text("SELECT count(*) FROM users"))
        roles = await connection.scalar(text("SELECT count(*) FROM roles"))
        vector = await connection.scalar(
            text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
        )
        functions = await connection.scalar(
            text("SELECT count(*) FROM pg_proc WHERE proname = 'bids_reject_update'")
        )
        columns = {
            c["name"]
            for c in await connection.run_sync(
                lambda c: inspect(c).get_columns("products")
            )
        }
    assert {"auctions", "bids"}.isdisjoint(tables) and {"products", "users"} <= tables
    assert (products, users, roles, vector, functions) == (4, 1, 3, 1, 0)
    assert "currency" not in columns
    await asyncio.to_thread(run_alembic, "upgrade", "head")  # and back up again


async def test_order_migration_downgrades_without_touching_earlier_data(
    engine: AsyncEngine,
) -> None:
    """0004 -> 0003 drops only carts/orders/payments; auctions, bids, products, users,
    roles and pgvector survive, and upgrading again restores the schema."""
    await asyncio.to_thread(run_alembic, "upgrade", "head")
    async with engine.begin() as connection:
        await connection.execute(USER_INSERT, {"email": "o@example.com"})
        await connection.execute(
            text(
                "INSERT INTO categories (id, name, slug) VALUES (gen_random_uuid(), 'C', 'c')"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO products (id, seller_id, category_id, title, slug, description,"
                " listing_type, status, price, stock)"
                " SELECT gen_random_uuid(), u.id, c.id, 'P', 'p', 'd', 'FIXED_PRICE',"
                " 'ACTIVE', 10, 3 FROM users u, categories c"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO orders (id, buyer_id, order_number, subtotal, total_amount,"
                " currency) SELECT gen_random_uuid(), id, 'ORD-X', 10, 10, 'INR' FROM users"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO order_items (id, order_id, product_id, seller_id,"
                " product_title_snapshot, quantity, unit_price, line_total, currency)"
                " SELECT gen_random_uuid(), o.id, p.id, p.seller_id, 'P', 1, 10, 10, 'INR'"
                " FROM orders o, products p"
            )
        )
    await asyncio.to_thread(run_alembic, "downgrade", "0003")
    async with engine.connect() as connection:
        tables = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
        counts = [
            await connection.scalar(text(f"SELECT count(*) FROM {name}"))
            for name in ("products", "users", "roles")
        ]
        vector = await connection.scalar(
            text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
        )
    phase5 = {"carts", "cart_items", "orders", "order_items", "mock_payments"}
    assert phase5.isdisjoint(tables) and {"auctions", "bids", "products"} <= tables
    assert counts == [1, 1, 3] and vector == 1
    await asyncio.to_thread(run_alembic, "upgrade", "head")
    async with engine.connect() as connection:
        tables = set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
    assert phase5 <= tables
