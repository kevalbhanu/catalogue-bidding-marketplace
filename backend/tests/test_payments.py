"""Mock payment, cancellation and the order read APIs."""

import uuid

import pytest
from sqlalchemy import func, select

from app.models import MockPayment, ProductStatus, RoleName
from tests.helpers import (
    create_user,
    make_category,
    make_fixed,
    set_product,
    sign_in,
    stock_of,
)


async def world(session_maker, **product):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, **product)
    return seller, pid


async def buyer(client, session_maker, email="buyer@example.com"):
    return await sign_in(client, session_maker, email, (RoleName.BUYER,))


async def order_for(client, headers, pid, quantity=2) -> dict:
    response = await client.post(
        "/api/checkout/buy-now",
        json={"product_id": str(pid), "quantity": quantity},
        headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
    )
    assert response.status_code == 201, response.text
    return response.json()


def pay_body(order, simulate="SUCCESS", **overrides):
    return {
        "amount": order["total_amount"],
        "currency": order["currency"],
        "simulate": simulate,
    } | overrides


async def pay(client, headers, order, simulate="SUCCESS", **overrides):
    return await client.post(
        f"/api/orders/{order['id']}/pay",
        json=pay_body(order, simulate, **overrides),
        headers=headers,
    )


async def payments(session_maker) -> list[MockPayment]:
    async with session_maker() as session:
        return list(await session.scalars(select(MockPayment)))


async def test_successful_payment_confirms_the_order(client, session_maker) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    response = await pay(client, headers, order)
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["payment_status"]) == ("CONFIRMED", "SUCCEEDED")
    assert body["paid_at"] is not None and body["total_amount"] == order["total_amount"]
    (payment,) = await payments(session_maker)
    assert payment.amount == body_total(body) and payment.status.value == "SUCCEEDED"
    assert payment.provider_reference.startswith("mock_")
    assert payment.provider_reference not in response.text  # internal detail
    assert await stock_of(session_maker, pid) == 3  # still deducted


def body_total(body):
    from decimal import Decimal

    return Decimal(body["total_amount"])


async def test_failed_payment_cancels_the_order_and_restores_stock_once(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    assert await stock_of(session_maker, pid) == 3
    response = await pay(client, headers, order, "FAILURE")
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["payment_status"]) == (
        "CANCELLED",
        "FAILED",
    )
    assert await stock_of(session_maker, pid) == 5
    for _ in range(2):  # repeating the request changes nothing
        again = await pay(client, headers, order, "FAILURE")
        assert again.status_code == 409
    retry = await pay(client, headers, order)  # a failed order cannot be revived
    assert retry.status_code == 409
    assert await stock_of(session_maker, pid) == 5
    assert len(await payments(session_maker)) == 1


async def test_repeated_payment_requests_create_no_second_record(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid)
    assert (await pay(client, headers, order)).status_code == 200
    again = await pay(client, headers, order)
    assert again.status_code == 409 and "not awaiting payment" in again.json()["detail"]
    assert len(await payments(session_maker)) == 1


async def test_a_successful_payment_is_never_downgraded(client, session_maker) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    await pay(client, headers, order)
    assert (await pay(client, headers, order, "FAILURE")).status_code == 409
    cancel = await client.post(f"/api/orders/{order['id']}/cancel", headers=headers)
    assert cancel.status_code == 409
    final = (await client.get(f"/api/orders/{order['id']}")).json()
    assert (final["status"], final["payment_status"]) == ("CONFIRMED", "SUCCEEDED")
    assert await stock_of(session_maker, pid) == 3


async def test_amount_and_currency_must_match_the_stored_order(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, price="100.00", stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    for override in ({"amount": "1.00"}, {"amount": "200.01"}, {"currency": "USD"}):
        response = await pay(client, headers, order, **override)
        assert response.status_code == 422
    after = (await client.get(f"/api/orders/{order['id']}")).json()
    assert after["status"] == "PENDING_PAYMENT" and await payments(session_maker) == []
    assert await stock_of(session_maker, pid) == 3


@pytest.mark.parametrize(
    "extra",
    [{"payment_status": "SUCCEEDED"}, {"status": "CONFIRMED"}, {"card_number": "4111"}],
)
async def test_clients_cannot_set_payment_or_order_state(
    client, session_maker, extra
) -> None:
    _, pid = await world(session_maker)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid)
    response = await client.post(
        f"/api/orders/{order['id']}/pay",
        json=pay_body(order) | extra,
        headers=headers,
    )
    assert response.status_code == 422
    assert (await client.get(f"/api/orders/{order['id']}")).json()["status"] == (
        "PENDING_PAYMENT"
    )


async def test_only_the_owner_can_pay_or_cancel(client, session_maker) -> None:
    _, pid = await world(session_maker, stock=5)
    alice = await buyer(client, session_maker, "alice@example.com")
    order = await order_for(client, alice, pid)
    mallory = await buyer(client, session_maker, "mallory@example.com")
    assert (await pay(client, mallory, order)).status_code == 404
    cancel = await client.post(f"/api/orders/{order['id']}/cancel", headers=mallory)
    assert cancel.status_code == 404
    assert (await client.get(f"/api/orders/{order['id']}")).status_code == 404
    assert await payments(session_maker) == []
    client.cookies.clear()
    assert (await pay(client, {}, order)).status_code == 401
    await buyer(client, session_maker, "alice@example.com")
    assert (await pay(client, {}, order)).status_code == 403  # CSRF


async def test_cancelling_releases_stock_exactly_once(client, session_maker) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 3)
    assert await stock_of(session_maker, pid) == 2
    for _ in range(3):
        response = await client.post(
            f"/api/orders/{order['id']}/cancel", headers=headers
        )
        assert response.status_code == 200 and response.json()["status"] == "CANCELLED"
    assert await stock_of(session_maker, pid) == 5
    assert (await pay(client, headers, order)).status_code == 409
    assert await payments(session_maker) == []


async def test_payment_never_touches_stock_of_a_product_edited_meanwhile(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    await set_product(session_maker, pid, stock=10)  # seller restocks
    await pay(client, headers, order, "FAILURE")
    assert await stock_of(session_maker, pid) == 12  # given back on top, once


# ------------------------------------------------------------------- order reads
async def test_orders_are_listed_per_buyer_with_pagination(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=50)
    alice = await buyer(client, session_maker, "alice@example.com")
    ids = [(await order_for(client, alice, pid, 1))["id"] for _ in range(5)]
    page = (await client.get("/api/orders?page=1&page_size=2")).json()
    assert (page["total"], page["total_pages"], len(page["items"])) == (5, 3, 2)
    assert page["items"][0]["id"] == ids[-1]  # newest first
    last = (await client.get("/api/orders?page=3&page_size=2")).json()
    assert [o["id"] for o in last["items"]] == [ids[0]]
    beyond = (await client.get("/api/orders?page=9&page_size=2")).json()
    assert beyond["items"] == [] and beyond["total"] == 5
    assert (await client.get("/api/orders?page_size=500")).status_code == 422
    await buyer(client, session_maker, "bob@example.com")
    assert (await client.get("/api/orders")).json()["total"] == 0
    assert (await client.get(f"/api/orders/{ids[0]}")).status_code == 404
    assert (await client.get(f"/api/orders/{uuid.uuid4()}")).status_code == 404


async def test_order_details_expose_no_internal_or_payment_secrets(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, title="Brass Lamp", price="100.00", stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    await pay(client, headers, order)
    body = (await client.get(f"/api/orders/{order['id']}")).json()
    assert set(body) == {
        "id",
        "order_number",
        "status",
        "payment_status",
        "subtotal",
        "total_amount",
        "currency",
        "is_auction_order",
        "created_at",
        "updated_at",
        "paid_at",
        "items",
    }
    assert set(body["items"][0]) == {
        "id",
        "product_id",
        "product_title_snapshot",
        "quantity",
        "unit_price",
        "line_total",
        "currency",
    }
    text = (await client.get("/api/orders")).text + str(body)
    for secret in ("mock_", "buyer_id", "seller_id", "idempotency_key", "@example.com"):
        assert secret not in text


async def test_order_history_is_a_snapshot(client, session_maker) -> None:
    _, pid = await world(session_maker, title="Brass Lamp", price="100.00", stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 2)
    await set_product(session_maker, pid, title="Renamed", price="999.00")
    body = (await client.get(f"/api/orders/{order['id']}")).json()
    item = body["items"][0]
    assert item["product_title_snapshot"] == "Brass Lamp"
    assert (item["unit_price"], body["total_amount"]) == ("100.00", "200.00")


async def test_deleting_a_product_keeps_the_order_line(client, session_maker) -> None:
    from sqlalchemy import text

    _, pid = await world(session_maker, title="Brass Lamp", stock=5)
    headers = await buyer(client, session_maker)
    order = await order_for(client, headers, pid, 1)
    async with session_maker() as session:
        await session.execute(text("DELETE FROM products WHERE id = :p"), {"p": pid})
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(MockPayment)) == 0
    item = (await client.get(f"/api/orders/{order['id']}")).json()["items"][0]
    assert item["product_id"] is None and item["product_title_snapshot"] == "Brass Lamp"
    cancel = await client.post(f"/api/orders/{order['id']}/cancel", headers=headers)
    assert cancel.status_code == 200  # nothing to restore, and no crash


async def test_sold_out_listing_stays_editable_and_stock_edits_still_apply(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=1)
    buyer_headers = await buyer(client, session_maker)
    await order_for(client, buyer_headers, pid, 1)  # stock is now 0 while ACTIVE
    assert await stock_of(session_maker, pid) == 0
    seller = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    url = f"/api/products/{pid}"
    edit = await client.patch(url, json={"title": "Still editable"}, headers=seller)
    assert edit.status_code == 200 and edit.json()["stock"] == 0
    bare = await client.patch(url, json={"stock": 4}, headers=seller)
    assert bare.status_code == 422  # a stock change needs expected_stock
    restock = await client.patch(
        url, json={"stock": 4, "expected_stock": 0}, headers=seller
    )
    assert restock.status_code == 200 and await stock_of(session_maker, pid) == 4


async def test_stale_form_cannot_overwrite_stock_sold_since_it_was_loaded(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=10)
    seller = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    loaded_stock = 10  # what the seller's browser holds
    buyer_headers = await buyer(client, session_maker)
    await order_for(client, buyer_headers, pid, 3)
    assert await stock_of(session_maker, pid) == 7
    url = f"/api/products/{pid}"
    # 1. An unrelated edit that omits stock never touches it.
    seller = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    assert (
        await client.patch(url, json={"title": "Renamed"}, headers=seller)
    ).status_code == 200
    assert await stock_of(session_maker, pid) == 7
    # 2. An explicit stock change based on the stale value is refused, not applied.
    stale = await client.patch(
        url,
        json={"stock": loaded_stock, "expected_stock": loaded_stock},
        headers=seller,
    )
    assert stale.status_code == 409 and "Stock changed to 7" in stale.json()["detail"]
    assert await stock_of(session_maker, pid) == 7
    # 3. The same change against the current value is accepted.
    fresh = await client.patch(
        url, json={"stock": 20, "expected_stock": 7}, headers=seller
    )
    assert fresh.status_code == 200 and await stock_of(session_maker, pid) == 20
    # 4. Malformed combinations are validation errors.
    for body in (
        {"expected_stock": 7},
        {"stock": 5},
        {"stock": 5, "expected_stock": None},
    ):
        assert (await client.patch(url, json=body, headers=seller)).status_code == 422


async def test_zero_stock_edits_never_make_a_product_purchasable(
    client, session_maker
) -> None:
    _, pid = await world(session_maker, stock=1)
    buyer_headers = await buyer(client, session_maker)
    await order_for(client, buyer_headers, pid, 1)
    seller = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    url = f"/api/products/{pid}"
    meta = await client.patch(
        url, json={"title": "Edited", "description": "New text"}, headers=seller
    )
    assert meta.status_code == 200 and meta.json()["stock"] == 0
    shown = (await client.get(url)).json()
    assert shown["stock"] == 0 and shown["title"] == "Edited"
    buyer_headers = await buyer(client, session_maker)  # back to the buyer's session
    blocked = await order_for_raw(client, buyer_headers, pid)
    assert blocked.status_code == 409 and "Out of stock" in blocked.json()["detail"]
    # Re-publishing a zero-stock listing is still refused.
    seller = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    await set_product(session_maker, pid, status=ProductStatus.DRAFT)
    again = await client.patch(url, json={"status": "ACTIVE"}, headers=seller)
    assert again.status_code == 422 and "without stock" in again.json()["detail"]
    assert await stock_of(session_maker, pid) == 0


async def order_for_raw(client, headers, pid):
    return await client.post(
        "/api/checkout/buy-now",
        json={"product_id": str(pid), "quantity": 1},
        headers=headers | {"Idempotency-Key": uuid.uuid4().hex},
    )
