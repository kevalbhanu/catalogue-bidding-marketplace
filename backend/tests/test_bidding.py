"""Bid validation, role/CSRF rules, and anti-sniping boundaries."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.models import Auction, Bid, Product, ProductStatus, RoleName
from app.services.auction_service import BidTooLowError, place_bid
from tests.helpers import (
    create_user,
    insert_product,
    make_auction,
    make_category,
    sign_in,
)

SETTINGS = get_settings()  # defaults: increment 1.00, window 120 s, extension 120 s


def now() -> datetime:
    return datetime.now(UTC)


async def setup_auction(session_maker, **kwargs):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    product_id = await make_auction(session_maker, seller.id, category.id, **kwargs)
    return seller, category, product_id


async def bid(session_maker, user, product_id, amount, *, at=None):
    async with session_maker() as session:
        return await place_bid(
            session, SETTINGS, user, product_id, Decimal(amount), now=at
        )


async def state(session_maker, product_id):
    async with session_maker() as session:
        product = await session.get(Product, product_id)
        auction = await session.scalar(
            select(Auction).where(Auction.product_id == product_id)
        )
        count = await session.scalar(select(func.count(Bid.id)))
        return product, auction, count


# ------------------------------------------------------------------- API rules
async def test_valid_bid_updates_price_count_and_returns_public_data(
    client, session_maker
) -> None:
    _, _, product_id = await setup_auction(session_maker)
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    response = await client.post(
        f"/api/products/{product_id}/bids", json={"amount": "101.00"}, headers=headers
    )
    body = response.json()
    assert response.status_code == 201
    assert body["amount"] == body["current_price"] == "101.00"
    assert (body["bid_count"], body["status"], body["extended"]) == (1, "LIVE", False)
    assert body["bidder_name"] == "Test U." and body["product_id"] == str(product_id)
    assert "email" not in response.text and "buyer@example.com" not in response.text
    info = (await client.get(f"/api/products/{product_id}/auction")).json()
    assert (info["current_price"], info["minimum_next_bid"]) == ("101.00", "102.00")


@pytest.mark.parametrize(
    ("amount", "expected"),
    [("100.99", 409), ("100.00", 409), ("101.00", 201)],  # minimum is 100 + 1.00
)
async def test_minimum_increment_boundary(
    client, session_maker, amount, expected
) -> None:
    _, _, product_id = await setup_auction(session_maker)
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    response = await client.post(
        f"/api/products/{product_id}/bids", json={"amount": amount}, headers=headers
    )
    assert response.status_code == expected
    if expected == 409:  # the error says what would have been accepted
        assert response.json()["current_price"] == "100.00"
        assert response.json()["minimum_bid"] == "101.00"


@pytest.mark.parametrize(
    "body",
    [
        {"amount": "0"},
        {"amount": "-5"},
        {"amount": "abc"},
        {"amount": "10.123"},
        {"amount": "1e400"},
        {"amount": "NaN"},
        {"amount": None},
        {},
        {"amount": "150", "bidder_id": str(uuid.uuid4())},  # client identity ignored
        {"amount": "9999999999999.00"},  # exceeds NUMERIC(12,2)
    ],
)
async def test_malformed_amounts_are_422(client, session_maker, body) -> None:
    _, _, product_id = await setup_auction(session_maker)
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    response = await client.post(
        f"/api/products/{product_id}/bids", json=body, headers=headers
    )
    assert response.status_code == 422
    assert (await state(session_maker, product_id))[2] == 0


async def test_authentication_role_and_csrf_are_enforced(client, session_maker) -> None:
    _, _, product_id = await setup_auction(session_maker)
    url = f"/api/products/{product_id}/bids"
    assert (await client.post(url, json={"amount": "150"})).status_code == 401
    seller_only = await sign_in(
        client, session_maker, "onlyseller@example.com", (RoleName.SELLER,)
    )
    assert (
        await client.post(url, json={"amount": "150"}, headers=seller_only)
    ).status_code == 403
    await sign_in(client, session_maker, "buyer@example.com", (RoleName.BUYER,))
    assert (
        await client.post(url, json={"amount": "150"})
    ).status_code == 403  # no CSRF header
    assert (
        await client.post(
            url, json={"amount": "150"}, headers={"X-CSRF-Token": "forged"}
        )
    ).status_code == 403
    assert (await state(session_maker, product_id))[2] == 0


async def test_seller_cannot_bid_on_own_listing(client, session_maker) -> None:
    _, _, product_id = await setup_auction(session_maker)
    headers = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    response = await client.post(
        f"/api/products/{product_id}/bids", json={"amount": "150"}, headers=headers
    )
    assert response.status_code == 409 and "own listing" in response.json()["detail"]


async def test_scheduled_ended_and_settled_auctions_reject_bids(
    client, session_maker
) -> None:
    seller = await create_user(session_maker, "s@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    t = now()
    scheduled = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="A",
        start=t + timedelta(hours=1),
        end=t + timedelta(hours=2),
    )
    ended = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="B",
        start=t - timedelta(hours=2),
        end=t - timedelta(hours=1),
    )
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    early = await client.post(
        f"/api/products/{scheduled}/bids", json={"amount": "150"}, headers=headers
    )
    late = await client.post(
        f"/api/products/{ended}/bids", json={"amount": "150"}, headers=headers
    )
    assert (early.status_code, late.status_code) == (409, 409)
    assert "not started" in early.json()["detail"] and "ended" in late.json()["detail"]
    from app.services import auction_service

    async with session_maker() as session:
        assert await auction_service.settle(session, ended)
    settled = await client.post(
        f"/api/products/{ended}/bids", json={"amount": "150"}, headers=headers
    )
    assert settled.status_code == 409


async def test_inactive_missing_and_fixed_price_products(client, session_maker) -> None:
    seller, category, _ = await setup_auction(session_maker)
    archived = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="Arch",
        status=ProductStatus.ARCHIVED,
    )
    fixed = await insert_product(session_maker, seller.id, category.id, title="Fixed")
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    body = {"amount": "150"}
    assert (
        await client.post(
            f"/api/products/{uuid.uuid4()}/bids", json=body, headers=headers
        )
    ).status_code == 404
    assert (
        await client.post(f"/api/products/{archived}/bids", json=body, headers=headers)
    ).status_code == 404
    assert (
        await client.post(f"/api/products/{fixed.id}/bids", json=body, headers=headers)
    ).status_code == 409


async def test_auction_row_is_created_on_demand_for_legacy_products(
    session_maker,
) -> None:
    seller = await create_user(session_maker, "s@example.com", (RoleName.SELLER,))
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    category = await make_category(session_maker)
    t = now()
    product = await insert_product(
        session_maker,
        seller.id,
        category.id,
        title="Legacy",
        listing_type=__import__(
            "app.models", fromlist=["ListingType"]
        ).ListingType.AUCTION,
        price=None,
        starting_price="40.00",
        auction_end_at=t + timedelta(hours=1),
    )
    async with session_maker() as session:  # no auctions row exists yet
        assert await session.scalar(select(func.count(Auction.id))) == 0
    # insert_product sets no start time; give it one so the row is a valid auction.
    async with session_maker() as session:
        row = await session.get(Product, product.id)
        row.auction_start_at = t - timedelta(hours=1)
        await session.commit()
    result = await bid(session_maker, buyer, product.id, "41.00")
    assert result.bid_count == 1


async def test_failed_bid_leaves_no_trace(session_maker) -> None:
    seller, _, product_id = await setup_auction(session_maker)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    with pytest.raises(BidTooLowError):
        await bid(session_maker, buyer, product_id, "100.50")
    with pytest.raises(ConflictError):
        await bid(session_maker, seller, product_id, "500")
    with pytest.raises(NotFoundError):
        await bid(session_maker, buyer, uuid.uuid4(), "500")
    _product, auction, count = await state(session_maker, product_id)
    assert (count, auction.bid_count, str(auction.current_price)) == (0, 0, "100.00")


# ---------------------------------------------------------------- anti-sniping
WINDOW = timedelta(seconds=SETTINGS.auction_anti_snipe_window_seconds)
EXTENSION = timedelta(seconds=SETTINGS.auction_anti_snipe_extension_seconds)


async def sniping_auction(session_maker):
    end = now() + timedelta(hours=1)
    _, _, product_id = await setup_auction(session_maker, end=end)
    buyer = await create_user(session_maker, "b@example.com", (RoleName.BUYER,))
    async with session_maker() as session:  # read back the DB-rounded end time
        end = (await session.get(Product, product_id)).auction_end_at
    return buyer, product_id, end


async def test_bid_just_outside_the_window_does_not_extend(session_maker) -> None:
    buyer, product_id, end = await sniping_auction(session_maker)
    result = await bid(
        session_maker, buyer, product_id, "110", at=end - WINDOW - timedelta(seconds=1)
    )
    assert result.extended is False and result.auction_end_at == end


async def test_bid_exactly_on_the_boundary_extends(session_maker) -> None:
    buyer, product_id, end = await sniping_auction(session_maker)
    result = await bid(session_maker, buyer, product_id, "110", at=end - WINDOW)
    assert result.extended is True and result.auction_end_at == end + EXTENSION
    assert (await state(session_maker, product_id))[0].auction_end_at == end + EXTENSION


async def test_bid_inside_the_window_extends_from_the_current_end(
    session_maker,
) -> None:
    buyer, product_id, end = await sniping_auction(session_maker)
    result = await bid(
        session_maker, buyer, product_id, "110", at=end - timedelta(seconds=5)
    )
    assert result.auction_end_at == end + EXTENSION


async def test_repeated_extensions_and_bid_after_extended_end(session_maker) -> None:
    buyer, product_id, end = await sniping_auction(session_maker)
    first = await bid(
        session_maker, buyer, product_id, "110", at=end - timedelta(seconds=10)
    )
    second = await bid(
        session_maker,
        buyer,
        product_id,
        "120",
        at=first.auction_end_at - timedelta(seconds=10),
    )
    assert second.auction_end_at == end + 2 * EXTENSION
    # Past the *original* end but inside the extended one: still accepted.
    third = await bid(
        session_maker,
        buyer,
        product_id,
        "130",
        at=end + timedelta(seconds=EXTENSION.seconds * 2 - 119),
    )
    assert third.bid_count == 3
    # After the final extended end: rejected, and the end time is unchanged.
    final_end = (await state(session_maker, product_id))[0].auction_end_at
    with pytest.raises(ConflictError, match="ended"):
        await bid(
            session_maker, buyer, product_id, "140", at=final_end + timedelta(seconds=1)
        )
    assert (await state(session_maker, product_id))[0].auction_end_at == final_end


async def test_rejected_bids_never_extend(session_maker) -> None:
    buyer, product_id, end = await sniping_auction(session_maker)
    with pytest.raises(BidTooLowError):
        await bid(
            session_maker, buyer, product_id, "100.10", at=end - timedelta(seconds=5)
        )
    assert (await state(session_maker, product_id))[0].auction_end_at == end
    assert (await state(session_maker, product_id))[2] == 0


async def test_extension_settings_come_from_the_server_not_the_client(
    client, session_maker
) -> None:
    _, _, product_id = await setup_auction(session_maker)
    headers = await sign_in(
        client, session_maker, "buyer@example.com", (RoleName.BUYER,)
    )
    response = await client.post(
        f"/api/products/{product_id}/bids",
        json={"amount": "150", "extension_seconds": 99999},
        headers=headers,
    )
    assert response.status_code == 422  # unknown fields are rejected
