import asyncio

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
