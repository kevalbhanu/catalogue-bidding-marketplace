"""Auction information, bid history, lifecycle states and access rules (API level)."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.models import Auction, AuctionStatus, ProductStatus, RoleName
from tests.helpers import (
    auction_payload,
    create_user,
    insert_product,
    make_auction,
    make_category,
    sign_in,
)

NOW = lambda: datetime.now(UTC)


async def _world(session_maker, **auction_kwargs):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    product_id = await make_auction(
        session_maker, seller.id, category.id, **auction_kwargs
    )
    return seller, category, product_id


async def test_info_for_live_auction_hides_reserve_and_private_data(
    client, session_maker
) -> None:
    _, _, product_id = await _world(
        session_maker, reserve="500.00", buy_now="900.00", title="Secret reserve"
    )
    response = await client.get(f"/api/products/{product_id}/auction")
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "LIVE"
    assert body["currency"] == "INR"
    assert body["starting_price"] == body["current_price"] == "100.00"
    assert body["minimum_next_bid"] == "101.00"
    assert body["has_reserve_price"] is True and body["buy_now_price"] == "900.00"
    assert body["bid_count"] == 0 and body["outcome"] == "NOT_SETTLED"
    assert body["winner"] is None and body["settled_at"] is None
    assert "reserve_price" not in body and "500" not in response.text
    assert "email" not in response.text


async def test_info_states_follow_the_clock(client, session_maker) -> None:
    seller = await create_user(session_maker, "s@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    now = NOW()
    scheduled = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="Later",
        start=now + timedelta(hours=1),
        end=now + timedelta(hours=2),
    )
    ended = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="Done",
        start=now - timedelta(hours=2),
        end=now - timedelta(hours=1),
    )
    assert (await client.get(f"/api/products/{scheduled}/auction")).json()[
        "status"
    ] == "SCHEDULED"
    assert (await client.get(f"/api/products/{ended}/auction")).json()[
        "status"
    ] == "ENDED"


async def test_auction_endpoints_reject_missing_inactive_and_fixed_price(
    client, session_maker
) -> None:
    seller, category, auction_id = await _world(session_maker)
    fixed = await insert_product(session_maker, seller.id, category.id, title="Fixed")
    draft = await make_auction(
        session_maker, seller.id, category.id, title="Draft", status=ProductStatus.DRAFT
    )
    for path in ("auction", "bids", "auction/events"):
        assert (
            await client.get(f"/api/products/{uuid.uuid4()}/{path}")
        ).status_code == 404
        assert (await client.get(f"/api/products/{draft}/{path}")).status_code == 404
        assert (await client.get(f"/api/products/{fixed.id}/{path}")).status_code == 409
    assert (await client.get(f"/api/products/{auction_id}/auction")).status_code == 200


async def test_auction_row_is_created_with_the_product_and_follows_edits(
    client, session_maker
) -> None:
    headers = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER,)
    )
    category = await make_category(session_maker)
    created = await client.post(
        "/api/products",
        json=auction_payload(category.id, starting_price="250.00"),
        headers=headers,
    )
    product_id = created.json()["id"]
    assert created.json()["currency"] == "INR"
    async with session_maker() as session:
        auction = await session.scalar(select(Auction))
        assert auction is not None
        assert (auction.status, str(auction.current_price)) == (
            AuctionStatus.SCHEDULED,
            "250.00",
        )
    patch = await client.patch(
        f"/api/products/{product_id}",
        json={"starting_price": "300.00"},
        headers=headers,
    )
    assert patch.status_code == 200
    async with session_maker() as session:
        assert str((await session.scalar(select(Auction))).current_price) == "300.00"
    # Turning it into a fixed-price listing removes the auction row.
    patch = await client.patch(
        f"/api/products/{product_id}",
        json={
            "listing_type": "FIXED_PRICE",
            "price": "99.00",
            "starting_price": None,
            "auction_start_at": None,
            "auction_end_at": None,
        },
        headers=headers,
    )
    assert patch.status_code == 200
    async with session_maker() as session:
        assert await session.scalar(select(Auction)) is None


async def test_seller_cannot_change_pricing_once_bids_exist(
    client, session_maker
) -> None:
    seller_headers = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER,)
    )
    category = await make_category(session_maker)
    now = NOW()
    created = await client.post(
        "/api/products",
        json=auction_payload(
            category.id,
            auction_start_at=(now - timedelta(hours=1)).isoformat(),
            auction_end_at=(now + timedelta(days=1)).isoformat(),
        ),
        headers=seller_headers,
    )
    product_id = created.json()["id"]
    assert (
        await client.patch(
            f"/api/products/{product_id}",
            json={"status": "ACTIVE"},
            headers=seller_headers,
        )
    ).status_code == 200
    buyer = await sign_in(client, session_maker, "buyer@example.com", (RoleName.BUYER,))
    assert (
        await client.post(
            f"/api/products/{product_id}/bids", json={"amount": "60.00"}, headers=buyer
        )
    ).status_code == 201
    seller_headers = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER,)
    )
    for change in ({"starting_price": "10.00"}, {"status": "DRAFT"}):
        response = await client.patch(
            f"/api/products/{product_id}", json=change, headers=seller_headers
        )
        assert response.status_code == 409
    # Unrelated edits still work, and re-sending unchanged values is allowed.
    ok = await client.patch(
        f"/api/products/{product_id}",
        json={"title": "Renamed", "starting_price": "50.00"},
        headers=seller_headers,
    )
    assert ok.status_code == 200


async def test_bid_history_is_public_paginated_newest_first_and_masked(
    client, session_maker
) -> None:
    _, _, product_id = await _world(session_maker)
    names = ("alice", "bob")
    for index, name in enumerate(names):
        await create_user(
            session_maker,
            f"{name}@example.com",
            (RoleName.BUYER,),
            full_name=f"{name.title()} Example",
        )
        headers = await sign_in(
            client, session_maker, f"{name}@example.com", (RoleName.BUYER,)
        )
        response = await client.post(
            f"/api/products/{product_id}/bids",
            json={"amount": str(110 + index * 10)},
            headers=headers,
        )
        assert response.status_code == 201
    client.cookies.clear()
    page = await client.get(f"/api/products/{product_id}/bids?page_size=1")
    body = page.json()
    assert page.status_code == 200
    assert (body["total"], body["total_pages"], len(body["items"])) == (2, 2, 1)
    assert body["items"][0]["amount"] == "120.00"
    assert body["items"][0]["bidder_name"] == "Bob E."
    second = (
        await client.get(f"/api/products/{product_id}/bids?page=2&page_size=1")
    ).json()
    assert second["items"][0]["amount"] == "110.00"
    assert set(body["items"][0]) == {"id", "amount", "bidder_name", "created_at"}
    assert "@" not in page.text
    assert (
        await client.get(f"/api/products/{product_id}/bids?page_size=500")
    ).status_code == 422


async def test_database_enforces_auction_shape_and_bid_immutability(
    session_maker, engine
) -> None:
    import pytest
    from sqlalchemy.exc import DBAPIError, IntegrityError

    _seller, _, product_id = await _world(session_maker)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    async with engine.begin() as connection:
        auction_id = await connection.scalar(
            text("SELECT id FROM auctions WHERE product_id = :p"), {"p": product_id}
        )
        await connection.execute(
            text(
                "INSERT INTO bids (id, auction_id, bidder_id, amount)"
                " VALUES (gen_random_uuid(), :a, :b, 150)"
            ),
            {"a": auction_id, "b": buyer.id},
        )
    for statement in (
        "UPDATE auctions SET bid_count = -1",
        "UPDATE auctions SET current_price = -1",
        "UPDATE auctions SET status = 'BOGUS'",
        "UPDATE auctions SET status = 'SETTLED'",  # no settled_at
        f"UPDATE auctions SET winner_user_id = '{buyer.id}'",  # winner without amount
        "UPDATE auctions SET settled_at = now()",  # result before settlement
    ):
        with pytest.raises(IntegrityError):
            async with engine.begin() as connection:
                await connection.execute(text(statement))
    with pytest.raises(IntegrityError):  # second auction for one product
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO auctions (id, product_id, current_price)"
                    " VALUES (gen_random_uuid(), :p, 1)"
                ),
                {"p": product_id},
            )
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO bids (id, auction_id, bidder_id, amount)"
                    " VALUES (gen_random_uuid(), :a, :b, 0)"
                ),
                {"a": auction_id, "b": buyer.id},
            )
    with pytest.raises(DBAPIError, match="bids are immutable"):
        async with engine.begin() as connection:
            await connection.execute(text("UPDATE bids SET amount = 999"))


async def test_bids_cannot_be_deleted_directly_but_cascade_with_the_product(
    session_maker, engine
) -> None:
    import pytest
    from sqlalchemy.exc import DBAPIError

    _seller, _, product_id = await _world(session_maker)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    async with engine.begin() as connection:
        auction_id = await connection.scalar(
            text("SELECT id FROM auctions WHERE product_id = :p"), {"p": product_id}
        )
        await connection.execute(
            text(
                "INSERT INTO bids (id, auction_id, bidder_id, amount)"
                " VALUES (gen_random_uuid(), :a, :b, 150)"
            ),
            {"a": auction_id, "b": buyer.id},
        )
    with pytest.raises(DBAPIError, match="bids are immutable"):
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM bids"))
    async with session_maker() as session:  # the ORM path is refused too
        from app.models import Bid

        with pytest.raises(DBAPIError, match="bids are immutable"):
            await session.delete(await session.scalar(select(Bid)))
            await session.flush()
    async with engine.begin() as connection:  # removing the product cascades
        await connection.execute(
            text("DELETE FROM products WHERE id = :p"), {"p": product_id}
        )
        assert await connection.scalar(text("SELECT count(*) FROM bids")) == 0
        assert await connection.scalar(text("SELECT count(*) FROM auctions")) == 0


async def test_admin_cannot_change_a_frozen_auction_either(
    client, session_maker
) -> None:
    from decimal import Decimal

    from app.core.config import get_settings
    from app.services.auction_service import place_bid

    _seller, _, product_id = await _world(session_maker)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    async with session_maker() as session:
        await place_bid(session, get_settings(), buyer, product_id, Decimal(150))
    admin = await sign_in(client, session_maker, "admin@example.com", (RoleName.ADMIN,))
    response = await client.patch(
        f"/api/products/{product_id}", json={"starting_price": "10.00"}, headers=admin
    )
    assert response.status_code == 409
    renamed = await client.patch(
        f"/api/products/{product_id}", json={"title": "Admin edit"}, headers=admin
    )
    assert renamed.status_code == 200
