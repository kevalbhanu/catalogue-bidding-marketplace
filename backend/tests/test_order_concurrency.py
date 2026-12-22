"""Overlapping requests on independent connections: overselling, double submits and
payment races. Each test checks the invariants afterwards, not just the status codes.

Limits: requests race inside one test process against one PostgreSQL server, which
proves the row locking and constraints, not behaviour across several app processes.
"""

import asyncio
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.models import MockPayment, Order, OrderStatus, Product, RoleName
from app.repositories import order_repository as repo
from tests.helpers import create_user, make_category, make_fixed, sign_in, stock_of
from tests.test_checkout import SETTINGS, settled_auction  # noqa: F401


@pytest.fixture
async def clients(client, session_maker):
    """Independent signed-in HTTP clients (own cookies), built on demand."""
    made: list[AsyncClient] = []

    async def build(emails: list[str]):
        from app.main import app

        result = []
        for email in emails:
            http = AsyncClient(
                transport=ASGITransport(app=app), base_url="http://localhost"
            )
            made.append(http)
            headers = await sign_in(http, session_maker, email, (RoleName.BUYER,))
            result.append((http, headers))
        return result

    yield build
    for http in made:
        await http.aclose()


async def world(session_maker, **product):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, **product)
    return seller, category, pid


async def buy(pair, pid, quantity=1, key=None):
    http, headers = pair
    extra = {"Idempotency-Key": key or uuid.uuid4().hex}  # default: a new attempt
    return await http.post(
        "/api/checkout/buy-now",
        json={"product_id": str(pid), "quantity": quantity},
        headers=headers | extra,
    )


async def add_to_cart(pair, pid, quantity=1):
    http, headers = pair
    response = await http.post(
        "/api/cart/items",
        json={"product_id": str(pid), "quantity": quantity},
        headers=headers,
    )
    assert response.status_code == 200


async def checkout(pair, key=None):
    http, headers = pair
    extra = {"Idempotency-Key": key} if key else {}
    return await http.post("/api/checkout", headers=headers | extra)


async def pay(pair, order, simulate):
    http, headers = pair
    return await http.post(
        f"/api/orders/{order['id']}/pay",
        json={
            "amount": order["total_amount"],
            "currency": order["currency"],
            "simulate": simulate,
        },
        headers=headers,
    )


async def count(session_maker, model) -> int:
    async with session_maker() as session:
        return await session.scalar(select(func.count(model.id)))


async def test_last_unit_goes_to_exactly_one_buyer(session_maker, clients) -> None:
    _, _, pid = await world(session_maker, stock=1)
    pairs = await clients(["a@example.com", "b@example.com"])
    results = await asyncio.gather(*(buy(pair, pid) for pair in pairs))
    assert sorted(r.status_code for r in results) == [201, 409]
    assert await stock_of(session_maker, pid) == 0
    assert await count(session_maker, Order) == 1


async def test_many_buyers_cannot_oversell(session_maker, clients) -> None:
    _, _, pid = await world(session_maker, stock=3)
    pairs = await clients([f"buyer{i}@example.com" for i in range(8)])
    results = await asyncio.gather(*(buy(pair, pid) for pair in pairs))
    codes = sorted(r.status_code for r in results)
    assert codes == [201] * 3 + [409] * 5
    assert await stock_of(session_maker, pid) == 0
    assert await count(session_maker, Order) == 3


async def test_concurrent_cart_checkouts_cannot_oversell(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=3)
    pairs = await clients([f"buyer{i}@example.com" for i in range(6)])
    for pair in pairs:
        await add_to_cart(pair, pid, 1)
    results = await asyncio.gather(*(checkout(pair) for pair in pairs))
    assert sorted(r.status_code for r in results) == [201] * 3 + [409] * 3
    assert await stock_of(session_maker, pid) == 0


async def test_double_submitted_checkout_makes_one_order(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=5)
    first, second = await clients(["same@example.com", "same@example.com"])
    await add_to_cart(first, pid, 2)
    results = await asyncio.gather(checkout(first), checkout(second))
    assert sorted(r.status_code for r in results) == [201, 409]
    assert await count(session_maker, Order) == 1
    assert await stock_of(session_maker, pid) == 3


async def test_concurrent_retries_with_one_key_return_one_order(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=5)
    pairs = await clients(["same@example.com"] * 4)
    await add_to_cart(pairs[0], pid, 2)
    results = await asyncio.gather(
        *(checkout(pair, key="same-key-0001") for pair in pairs)
    )
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert await stock_of(session_maker, pid) == 3
    buys = await asyncio.gather(
        *(buy(pair, pid, 1, key="buy-key-0001") for pair in pairs)
    )
    assert len({r.json()["id"] for r in buys}) == 1
    assert await stock_of(session_maker, pid) == 2
    assert await count(session_maker, Order) == 2


async def test_carts_with_the_same_products_in_opposite_order_do_not_deadlock(
    session_maker, clients
) -> None:
    seller, category, first = await world(session_maker, stock=50)
    second = await make_fixed(
        session_maker, seller.id, category.id, title="Vase", stock=50
    )
    pairs = await clients([f"buyer{i}@example.com" for i in range(8)])
    for index, pair in enumerate(pairs):
        order = (first, second) if index % 2 else (second, first)
        for pid in order:
            await add_to_cart(pair, pid, 1)
    results = await asyncio.wait_for(
        asyncio.gather(*(checkout(pair) for pair in pairs)), 30
    )
    assert {r.status_code for r in results} == {201}
    assert (
        await stock_of(session_maker, first),
        await stock_of(session_maker, second),
    ) == (42, 42)


async def test_checkout_waits_for_a_row_lock_and_then_sees_fresh_stock(
    session_maker, clients
) -> None:
    """Deterministic: a competing transaction holds the product, then removes stock."""
    _, _, pid = await world(session_maker, stock=2)
    (pair,) = await clients(["a@example.com"])
    async with session_maker() as holder:
        product = (await repo.lock_products(holder, [pid]))[pid]
        waiting = asyncio.create_task(buy(pair, pid, 2))
        await asyncio.sleep(0.5)
        assert not waiting.done()  # blocked on the product row lock
        product.stock = 1  # e.g. the seller lowered the stock first
        await holder.commit()
    response = await waiting
    assert (
        response.status_code == 409 and "Only 1 in stock" in response.json()["detail"]
    )
    assert await stock_of(session_maker, pid) == 1
    assert await count(session_maker, Order) == 0


async def test_racing_payment_attempts_end_in_one_consistent_state(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=40)
    (pair,) = await clients(["a@example.com"])
    for _ in range(6):
        order = (await buy(pair, pid, 2)).json()
        results = await asyncio.gather(
            pay(pair, order, "SUCCESS"),
            pay(pair, order, "FAILURE"),
            pay(pair, order, "SUCCESS"),
            pay(pair, order, "FAILURE"),
        )
        assert sorted(r.status_code for r in results) == [200, 409, 409, 409]
        winner = next(r for r in results if r.status_code == 200).json()
        stored = (await pair[0].get(f"/api/orders/{order['id']}")).json()
        assert (stored["status"], stored["payment_status"]) == (
            winner["status"],
            winner["payment_status"],
        )
        assert (stored["status"], stored["payment_status"]) in {
            ("CONFIRMED", "SUCCEEDED"),
            ("CANCELLED", "FAILED"),
        }
    async with session_maker() as session:
        assert await session.scalar(select(func.count(MockPayment.id))) == 6
        confirmed = await session.scalar(
            select(func.count(Order.id)).where(Order.status == OrderStatus.CONFIRMED)
        )
    # Each confirmed order keeps its 2 units deducted; each failed one gave them back.
    assert await stock_of(session_maker, pid) == 40 - 2 * confirmed


async def test_cancel_racing_payment_never_leaves_a_paid_cancelled_order(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=40)
    (pair,) = await clients(["a@example.com"])
    for _ in range(6):
        order = (await buy(pair, pid, 2)).json()
        http, headers = pair
        results = await asyncio.gather(
            pay(pair, order, "SUCCESS"),
            http.post(f"/api/orders/{order['id']}/cancel", headers=headers),
        )
        stored = (await http.get(f"/api/orders/{order['id']}")).json()
        if stored["status"] == "CONFIRMED":
            assert (
                results[1].status_code == 409
                and stored["payment_status"] == "SUCCEEDED"
            )
        else:
            assert stored["status"] == "CANCELLED" and results[0].status_code == 409
            assert stored["payment_status"] == "PENDING"
    async with session_maker() as session:
        confirmed = await session.scalar(
            select(func.count(Order.id)).where(Order.status == OrderStatus.CONFIRMED)
        )
    assert await stock_of(session_maker, pid) == 40 - 2 * confirmed


async def test_concurrent_auction_purchases_create_one_order(
    session_maker, clients
) -> None:
    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker)
    winner = await create_user(session_maker, "winner@example.com", (RoleName.BUYER,))
    pid = await settled_auction(session_maker, seller, category, [(winner, "300")])
    pairs = await clients(["winner@example.com"] * 6)
    results = await asyncio.gather(
        *(
            http.post(f"/api/checkout/auctions/{pid}", headers=headers)
            for http, headers in pairs
        )
    )
    assert sorted(r.status_code for r in results) == [201] + [409] * 5
    assert await count(session_maker, Order) == 1
    assert await stock_of(session_maker, pid) == 0
    stray = uuid.uuid4()  # unrelated id: still a clean 404 under load
    http, headers = pairs[0]
    assert (
        await http.post(f"/api/checkout/auctions/{stray}", headers=headers)
    ).status_code == 404


async def test_one_key_on_different_products_never_creates_two_orders(
    session_maker, clients
) -> None:
    """Different products share no product lock; the unique index must decide."""
    seller, category, first = await world(session_maker, stock=9)
    second = await make_fixed(session_maker, seller.id, category.id, title="B", stock=9)
    pairs = await clients(["same@example.com"] * 2)
    results = await asyncio.gather(
        buy(pairs[0], first, 1, key="shared-key-01"),
        buy(pairs[1], second, 1, key="shared-key-01"),
    )
    assert sorted(r.status_code for r in results) == [201, 409]  # never a 500
    assert await count(session_maker, Order) == 1
    assert (
        await stock_of(session_maker, first) + await stock_of(session_maker, second)
        == 17
    )


async def test_duplicate_buy_now_with_one_key_creates_one_order(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=5)
    pairs = await clients(["same@example.com"] * 6)
    results = await asyncio.gather(
        *(buy(p, pid, 2, key="double-click-01") for p in pairs)
    )
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert (
        await count(session_maker, Order) == 1
        and await stock_of(session_maker, pid) == 3
    )


async def test_stock_edit_racing_checkout_never_overwrites_the_sale(
    session_maker, clients
) -> None:
    _, _, pid = await world(session_maker, stock=10)
    buyer_pair, (seller_http, seller_headers) = await clients(
        ["buyer@example.com", "seller@example.com"]
    )
    for round_ in range(5):
        async with session_maker() as session:
            before = (await session.get(Product, pid)).stock
        edit, order = await asyncio.gather(
            seller_http.patch(
                f"/api/products/{pid}",
                json={"stock": 50 + round_, "expected_stock": before},
                headers=seller_headers,
            ),
            buy(buyer_pair, pid, 3),
        )
        after = await stock_of(session_maker, pid)
        assert order.status_code == 201
        if edit.status_code == 200:  # edit first: the sale came out of the new stock
            assert after == 50 + round_ - 3
        else:  # sale first: the stale edit was refused, nothing was overwritten
            assert edit.status_code == 409 and after == before - 3
