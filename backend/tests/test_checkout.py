"""Cart checkout, Buy Now and auction-winner purchase (sequential behaviour)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.models import (
    CartItem,
    Order,
    OrderItem,
    OrderStatus,
    PaymentStatus,
    ProductStatus,
    RoleName,
)
from app.services import auction_service
from app.services.order_service import single_currency
from tests.helpers import (
    create_user,
    make_auction,
    make_category,
    make_fixed,
    set_product,
    sign_in,
    stock_of,
)

SETTINGS = get_settings()


async def world(session_maker):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    return seller, category


async def buyer(client, session_maker, email="buyer@example.com"):
    return await sign_in(client, session_maker, email, (RoleName.BUYER,))


async def add(client, headers, pid, quantity=1):
    response = await client.post(
        "/api/cart/items",
        json={"product_id": str(pid), "quantity": quantity},
        headers=headers,
    )
    assert response.status_code == 200, response.text


async def count(session_maker, model) -> int:
    async with session_maker() as session:
        return await session.scalar(select(func.count(model.id)))


# ------------------------------------------------------------------ cart checkout
async def test_cart_checkout_creates_a_pending_order_and_clears_the_cart(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    lamp = await make_fixed(
        session_maker, seller.id, category.id, title="Lamp", price="100.00", stock=5
    )
    vase = await make_fixed(
        session_maker, seller.id, category.id, title="Vase", price="25.50", stock=4
    )
    headers = await buyer(client, session_maker)
    await add(client, headers, lamp, 2)
    await add(client, headers, vase, 3)
    response = await client.post("/api/checkout", headers=headers)
    assert response.status_code == 201
    order = response.json()
    assert order["status"] == "PENDING_PAYMENT" and order["payment_status"] == "PENDING"
    assert order["order_number"].startswith("ORD-") and order["paid_at"] is None
    assert (order["subtotal"], order["total_amount"], order["currency"]) == (
        "276.50",
        "276.50",
        "INR",
    )
    lines = {i["product_title_snapshot"]: i for i in order["items"]}
    assert lines["Lamp"]["line_total"] == "200.00"
    assert lines["Vase"]["unit_price"] == "25.50" and lines["Vase"]["quantity"] == 3
    assert order["is_auction_order"] is False
    assert (
        await stock_of(session_maker, lamp),
        await stock_of(session_maker, vase),
    ) == (3, 1)
    assert (await client.get("/api/cart")).json()["items"] == []


async def test_empty_cart_is_rejected(client, session_maker) -> None:
    headers = await buyer(client, session_maker)
    response = await client.post("/api/checkout", headers=headers)
    assert response.status_code == 409 and "empty" in response.json()["detail"]
    assert await count(session_maker, Order) == 0


async def test_checkout_uses_the_current_price_not_the_price_at_add_time(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, price="100.00")
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 2)
    await set_product(session_maker, pid, price="130.00")
    order = (await client.post("/api/checkout", headers=headers)).json()
    assert order["total_amount"] == "260.00"
    assert order["items"][0]["unit_price"] == "130.00"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"status": ProductStatus.ARCHIVED}, "no longer available"),
        ({"status": ProductStatus.DRAFT}, "no longer available"),
        ({"stock": 1}, "Only 1 in stock"),
        ({"stock": 0}, "Out of stock"),
    ],
)
async def test_checkout_revalidates_every_product(
    client, session_maker, change, message
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 2)
    await set_product(session_maker, pid, **change)
    response = await client.post("/api/checkout", headers=headers)
    assert response.status_code == 409 and message in response.json()["detail"]
    assert await count(session_maker, Order) == 0
    assert await count(session_maker, CartItem) == 1  # cart kept for the buyer


async def test_a_failing_line_rolls_the_whole_checkout_back(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    good = await make_fixed(
        session_maker, seller.id, category.id, title="Good", stock=5
    )
    bad = await make_fixed(session_maker, seller.id, category.id, title="Bad", stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, good, 2)
    await add(client, headers, bad, 2)
    await set_product(session_maker, bad, stock=1)
    assert (await client.post("/api/checkout", headers=headers)).status_code == 409
    assert await stock_of(session_maker, good) == 5  # nothing was deducted
    assert await count(session_maker, Order) == 0
    assert await count(session_maker, OrderItem) == 0
    assert await count(session_maker, CartItem) == 2


async def test_database_failure_during_checkout_leaves_no_trace(
    client, session_maker, monkeypatch
) -> None:
    from app.services import order_service

    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 2)

    async def boom(*_args, **_kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(order_service.repo, "add_order", boom)
    with pytest.raises(RuntimeError):
        await client.post("/api/checkout", headers=headers)
    monkeypatch.undo()
    assert await stock_of(session_maker, pid) == 5
    assert await count(session_maker, Order) == 0
    assert await count(session_maker, CartItem) == 1


def test_mixed_currencies_are_never_added_together() -> None:
    assert single_currency({"INR"}) == "INR"
    for currencies in ({"INR", "USD"}, set()):
        with pytest.raises(ConflictError):
            single_currency(currencies)


async def test_checkout_with_idempotency_key_returns_the_same_order(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 2)
    keyed = headers | {"Idempotency-Key": "retry-key-0001"}
    first = await client.post("/api/checkout", headers=keyed)
    second = await client.post("/api/checkout", headers=keyed)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert await count(session_maker, Order) == 1
    assert await stock_of(session_maker, pid) == 3  # deducted once
    third = await client.post("/api/checkout", headers=headers)  # no key, empty cart
    assert third.status_code == 409


async def test_idempotency_keys_are_per_buyer(client, session_maker) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    keyed = {"Idempotency-Key": "shared-key-0001"}
    alice = await buyer(client, session_maker, "alice@example.com")
    await add(client, alice, pid)
    a = await client.post("/api/checkout", headers=alice | keyed)
    bob = await buyer(client, session_maker, "bob@example.com")
    await add(client, bob, pid)
    b = await client.post("/api/checkout", headers=bob | keyed)
    assert a.json()["id"] != b.json()["id"] and await count(session_maker, Order) == 2


async def test_checkout_requires_buyer_csrf_and_a_valid_key(
    client, session_maker
) -> None:
    client.cookies.clear()
    assert (await client.post("/api/checkout")).status_code == 401
    headers = await buyer(client, session_maker)
    assert (await client.post("/api/checkout")).status_code == 403  # no CSRF
    short = await client.post(
        "/api/checkout", headers=headers | {"Idempotency-Key": "x"}
    )
    assert short.status_code == 422


async def test_database_refuses_contradictory_order_states(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid)
    order_id = (await client.post("/api/checkout", headers=headers)).json()["id"]
    for change in (
        {"status": OrderStatus.CONFIRMED},  # paid without payment
        {"payment_status": PaymentStatus.SUCCEEDED},  # payment without confirmation
        {"paid_at": datetime.now(UTC)},
    ):
        async with session_maker() as session:
            order = await session.get(Order, uuid.UUID(order_id))
            for key, value in change.items():
                setattr(order, key, value)
            with pytest.raises(IntegrityError):
                await session.commit()


# --------------------------------------------------------------------- Buy Now
async def buy_now(client, headers, pid, quantity=1, **extra):
    return await client.post(
        "/api/checkout/buy-now",
        json={"product_id": str(pid), "quantity": quantity, **extra},
        headers={"Idempotency-Key": uuid.uuid4().hex} | headers,  # a new attempt
    )


async def test_buy_now_creates_an_order_from_database_values(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(
        session_maker, seller.id, category.id, title="Clock", price="80.00", stock=4
    )
    headers = await buyer(client, session_maker)
    response = await buy_now(client, headers, pid, 3)
    assert response.status_code == 201
    order = response.json()
    assert order["total_amount"] == "240.00" and order["status"] == "PENDING_PAYMENT"
    assert order["items"][0]["product_title_snapshot"] == "Clock"
    assert await stock_of(session_maker, pid) == 1
    assert (await client.get("/api/cart")).json()["items"] == []  # cart untouched


async def test_buy_now_ignores_client_prices_and_identity(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, price="80.00")
    headers = await buyer(client, session_maker)
    for extra in ({"price": "1.00"}, {"total": "1.00"}, {"buyer_id": "x"}):
        assert (await buy_now(client, headers, pid, **extra)).status_code == 422
    assert await count(session_maker, Order) == 0


async def test_buy_now_rejects_ineligible_products(client, session_maker) -> None:
    seller, category = await world(session_maker)
    fixed = await make_fixed(session_maker, seller.id, category.id, stock=2)
    auction = await make_auction(session_maker, seller.id, category.id)
    headers = await buyer(client, session_maker)
    assert (await buy_now(client, headers, auction)).status_code == 409
    assert (await buy_now(client, headers, fixed, 3)).status_code == 409
    for status in (ProductStatus.ARCHIVED, ProductStatus.DRAFT):  # not visible: 404
        await set_product(session_maker, fixed, status=status)
        assert (await buy_now(client, headers, fixed)).status_code == 404
    missing = await buy_now(client, headers, uuid.uuid4())
    assert missing.status_code == 404
    for bad in (0, -1, 10001):
        assert (await buy_now(client, headers, fixed, bad)).status_code == 422
    own = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    await set_product(session_maker, fixed, status=ProductStatus.ACTIVE)
    mine = await buy_now(client, own, fixed)
    assert mine.status_code == 409 and "your own" in mine.json()["detail"]
    assert await count(session_maker, Order) == 0
    assert await stock_of(session_maker, fixed) == 2


async def test_buy_now_retry_with_the_same_key_creates_one_order(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    headers = await buyer(client, session_maker) | {"Idempotency-Key": "buy-now-0001"}
    one = await buy_now(client, headers, pid, 2)
    two = await buy_now(client, headers, pid, 2)
    assert one.json()["id"] == two.json()["id"]
    assert await count(session_maker, Order) == 1
    assert await stock_of(session_maker, pid) == 3


async def test_buy_now_requires_buyer_role_and_csrf(client, session_maker) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id)
    client.cookies.clear()
    assert (await buy_now(client, {}, pid)).status_code == 401
    admin = await sign_in(client, session_maker, "a@example.com", (RoleName.ADMIN,))
    assert (await buy_now(client, admin, pid)).status_code == 403
    await buyer(client, session_maker)
    assert (await buy_now(client, {}, pid)).status_code == 403


# ------------------------------------------------------------ auction purchase
async def settled_auction(session_maker, seller, category, bids, *, reserve=None):
    """An ended auction that has been through the real settlement service."""
    now = datetime.now(UTC)
    pid = await make_auction(
        session_maker,
        seller.id,
        category.id,
        reserve=reserve,
        start=now - timedelta(hours=3),
        end=now - timedelta(minutes=5),
    )
    for index, (user, amount) in enumerate(bids):
        async with session_maker() as session:
            await auction_service.place_bid(
                session,
                SETTINGS,
                user,
                pid,
                Decimal(amount),
                now=now - timedelta(hours=2) + timedelta(minutes=index),
            )
    async with session_maker() as session:
        await auction_service.advance(session, pid)
    return pid


async def auction_world(session_maker, **kwargs):
    seller, category = await world(session_maker)
    winner = await create_user(session_maker, "winner@example.com", (RoleName.BUYER,))
    loser = await create_user(session_maker, "loser@example.com", (RoleName.BUYER,))
    pid = await settled_auction(
        session_maker,
        seller,
        category,
        [(loser, "150"), (winner, "275.50")],
        **kwargs,
    )
    return seller, winner, loser, pid


async def sign(client, session_maker, email):
    return await sign_in(client, session_maker, email, (RoleName.BUYER,))


async def test_settled_winner_pays_the_winning_bid(client, session_maker) -> None:
    _, _, _, pid = await auction_world(session_maker, reserve="200.00")
    headers = await sign(client, session_maker, "winner@example.com")
    status = (await client.get(f"/api/checkout/auctions/{pid}")).json()
    assert status["eligible"] is True and status["amount"] == "275.50"
    response = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
    assert response.status_code == 201
    order = response.json()
    assert order["is_auction_order"] is True and order["currency"] == "INR"
    assert order["total_amount"] == "275.50" and len(order["items"]) == 1
    assert order["items"][0]["quantity"] == 1
    assert order["items"][0]["unit_price"] == "275.50"  # not the starting price
    assert await stock_of(session_maker, pid) == 0
    again = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
    assert again.status_code == 409 and "already exists" in again.json()["detail"]
    after = (await client.get(f"/api/checkout/auctions/{pid}")).json()
    assert after["eligible"] is False and after["order_id"] == order["id"]
    assert await count(session_maker, Order) == 1


async def test_non_winners_cannot_purchase_and_learn_nothing(
    client, session_maker
) -> None:
    _, _, _, pid = await auction_world(session_maker)
    headers = await sign(client, session_maker, "loser@example.com")
    denied = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
    assert denied.status_code == 403
    status = (await client.get(f"/api/checkout/auctions/{pid}")).json()
    assert status["eligible"] is False and status["amount"] is None
    other = await sign(client, session_maker, "stranger@example.com")
    assert (
        await client.post(f"/api/checkout/auctions/{pid}", headers=other)
    ).status_code == 403
    assert await count(session_maker, Order) == 0


async def test_unsettled_auctions_cannot_be_purchased(client, session_maker) -> None:
    seller, category = await world(session_maker)
    winner = await create_user(session_maker, "winner@example.com", (RoleName.BUYER,))
    live = await make_auction(session_maker, seller.id, category.id)
    async with session_maker() as session:
        await auction_service.place_bid(session, SETTINGS, winner, live, Decimal(150))
    # Ended by the clock, but the worker has not settled it yet.
    now = datetime.now(UTC)
    ended = await make_auction(
        session_maker,
        seller.id,
        category.id,
        title="Ended",
        start=now - timedelta(hours=3),
        end=now - timedelta(minutes=5),
    )
    async with session_maker() as session:
        await auction_service.place_bid(
            session, SETTINGS, winner, ended, Decimal(150), now=now - timedelta(hours=1)
        )
    headers = await sign(client, session_maker, "winner@example.com")
    for pid in (live, ended):
        response = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
        assert response.status_code == 409 and "settled" in response.json()["detail"]
    assert await count(session_maker, Order) == 0


async def test_unmet_reserve_or_no_bids_cannot_be_purchased(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    bidder = await create_user(session_maker, "winner@example.com", (RoleName.BUYER,))
    below = await settled_auction(
        session_maker, seller, category, [(bidder, "150")], reserve="500.00"
    )
    nobody = await settled_auction(session_maker, seller, category, [])
    headers = await sign(client, session_maker, "winner@example.com")
    for pid in (below, nobody):
        response = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
        assert (
            response.status_code == 409
            and "without a winning" in response.json()["detail"]
        )
    assert await count(session_maker, Order) == 0


async def test_failed_auction_order_can_be_retried_but_never_duplicated(
    client, session_maker
) -> None:
    _, _, _, pid = await auction_world(session_maker)
    headers = await sign(client, session_maker, "winner@example.com")
    first = (await client.post(f"/api/checkout/auctions/{pid}", headers=headers)).json()
    cancel = await client.post(f"/api/orders/{first['id']}/cancel", headers=headers)
    assert cancel.status_code == 200 and await stock_of(session_maker, pid) == 1
    second = await client.post(f"/api/checkout/auctions/{pid}", headers=headers)
    assert second.status_code == 201 and second.json()["id"] != first["id"]
    async with session_maker() as session:  # the database agrees: one live order
        live = await session.scalar(
            select(func.count(Order.id)).where(Order.status != OrderStatus.CANCELLED)
        )
    assert live == 1


async def test_auction_purchase_needs_buyer_csrf_and_an_auction(
    client, session_maker
) -> None:
    seller, _, _, pid = await auction_world(session_maker)
    other = await make_category(session_maker, "Other")
    fixed = await make_fixed(session_maker, seller.id, other.id)
    client.cookies.clear()
    assert (await client.get(f"/api/checkout/auctions/{pid}")).status_code == 401
    assert (await client.post(f"/api/checkout/auctions/{pid}")).status_code == 401
    headers = await sign(client, session_maker, "winner@example.com")
    assert (await client.post(f"/api/checkout/auctions/{pid}")).status_code == 403
    for target in (fixed, uuid.uuid4()):
        assert (
            await client.post(f"/api/checkout/auctions/{target}", headers=headers)
        ).status_code == 404


async def test_a_key_cannot_be_reused_for_a_different_request(
    client, session_maker
) -> None:
    seller, category = await world(session_maker)
    first = await make_fixed(session_maker, seller.id, category.id, title="A", stock=9)
    second = await make_fixed(session_maker, seller.id, category.id, title="B", stock=9)
    headers = await buyer(client, session_maker) | {"Idempotency-Key": "reused-key-01"}
    assert (await buy_now(client, headers, first, 2)).status_code == 201
    assert (await buy_now(client, headers, first, 2)).status_code == 201  # replay
    for other in ((first, 3), (second, 2)):  # different quantity / product
        response = await buy_now(client, headers, *other)
        assert (
            response.status_code == 409
            and "Idempotency-Key" in response.json()["detail"]
        )
    await add(client, headers, second, 1)  # a cart checkout is a different request too
    assert (await client.post("/api/checkout", headers=headers)).status_code == 409
    assert await count(session_maker, Order) == 1
    assert (
        await stock_of(session_maker, first),
        await stock_of(session_maker, second),
    ) == (7, 9)
    assert await count(session_maker, CartItem) == 1  # cart untouched


async def test_buy_now_requires_an_idempotency_key(client, session_maker) -> None:
    seller, category = await world(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, stock=5)
    headers = await buyer(client, session_maker)
    body = {"product_id": str(pid), "quantity": 1}
    missing = await client.post("/api/checkout/buy-now", json=body, headers=headers)
    assert (
        missing.status_code == 422 and "idempotency-key" in str(missing.json()).lower()
    )
    short = await client.post(
        "/api/checkout/buy-now", json=body, headers=headers | {"Idempotency-Key": "abc"}
    )
    assert short.status_code == 422
    assert (
        await count(session_maker, Order) == 0
        and await stock_of(session_maker, pid) == 5
    )
    # Each intentional purchase uses its own key and gets its own order.
    one = await buy_now(client, headers, pid)
    two = await buy_now(client, headers, pid)
    assert (
        one.status_code == two.status_code == 201
        and one.json()["id"] != two.json()["id"]
    )
    assert await stock_of(session_maker, pid) == 3


async def test_cors_allows_the_idempotency_key_header(client) -> None:
    response = await client.options(
        "/api/checkout/buy-now",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "idempotency-key,content-type",
        },
    )
    assert response.status_code == 200
    assert "idempotency-key" in response.headers["access-control-allow-headers"].lower()
