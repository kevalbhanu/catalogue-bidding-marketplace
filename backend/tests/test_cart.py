"""Cart API: buyer-only, session-scoped, prices read live, never reservations."""

import pytest
from sqlalchemy import func, select

from app.models import CartItem, ProductStatus, RoleName
from tests.helpers import (
    create_user,
    make_auction,
    make_category,
    make_fixed,
    set_product,
    sign_in,
)


async def world(session_maker, **product):
    seller = await create_user(
        session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    category = await make_category(session_maker)
    pid = await make_fixed(session_maker, seller.id, category.id, **product)
    return seller, category, pid


async def buyer(client, session_maker, email="buyer@example.com"):
    return await sign_in(client, session_maker, email, (RoleName.BUYER,))


async def add(client, headers, pid, quantity=1):
    return await client.post(
        "/api/cart/items",
        json={"product_id": str(pid), "quantity": quantity},
        headers=headers,
    )


async def test_empty_cart(client, session_maker) -> None:
    headers = await buyer(client, session_maker)
    body = (await client.get("/api/cart")).json()
    assert body["items"] == [] and body["can_checkout"] is False
    assert body["subtotal"] == body["total"] == "0.00" and body["currency"] == "INR"
    assert (await client.delete("/api/cart", headers=headers)).status_code == 200


async def test_add_item_returns_live_priced_lines(client, session_maker) -> None:
    _, _, pid = await world(session_maker, price="250.50", title="Brass Lamp")
    headers = await buyer(client, session_maker)
    response = await add(client, headers, pid, 2)
    assert response.status_code == 200
    body = response.json()
    (item,) = body["items"]
    assert item["title"] == "Brass Lamp" and item["currency"] == "INR"
    assert (item["unit_price"], item["quantity"], item["line_total"]) == (
        "250.50",
        2,
        "501.00",
    )
    assert item["available"] is True and item["issue"] is None
    assert body["subtotal"] == body["total"] == "501.00" and body["can_checkout"]
    assert body["item_count"] == 2


async def test_adding_the_same_product_updates_the_existing_line(
    client, session_maker
) -> None:
    _, _, pid = await world(session_maker, stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 2)
    body = (await add(client, headers, pid, 2)).json()
    assert len(body["items"]) == 1 and body["items"][0]["quantity"] == 4
    over = await add(client, headers, pid, 2)  # 4 + 2 > stock 5
    assert over.status_code == 409 and "Only 5 in stock" in over.json()["detail"]
    async with session_maker() as session:
        assert await session.scalar(select(func.count(CartItem.id))) == 1


async def test_update_remove_and_clear(client, session_maker) -> None:
    _, category, first = await world(session_maker, stock=3)
    seller_id = (await create_user(session_maker, "s2@example.com")).id
    second = await make_fixed(session_maker, seller_id, category.id, title="Vase")
    headers = await buyer(client, session_maker)
    await add(client, headers, first)
    body = (await add(client, headers, second)).json()
    item_id = body["items"][0]["id"]
    updated = await client.patch(
        f"/api/cart/items/{item_id}", json={"quantity": 3}, headers=headers
    )
    assert updated.json()["items"][0]["quantity"] == 3
    too_many = await client.patch(
        f"/api/cart/items/{item_id}", json={"quantity": 4}, headers=headers
    )
    assert too_many.status_code == 409
    removed = await client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert [i["title"] for i in removed.json()["items"]] == ["Vase"]
    cleared = await client.delete("/api/cart", headers=headers)
    assert cleared.json()["items"] == []
    gone = await client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert gone.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"quantity": 1},  # no product
        {"product_id": "x", "quantity": 1},
        {"product_id": "00000000-0000-0000-0000-000000000000", "quantity": 0},
        {"product_id": "00000000-0000-0000-0000-000000000000", "quantity": -3},
        {"product_id": "00000000-0000-0000-0000-000000000000", "quantity": "two"},
        {"product_id": "00000000-0000-0000-0000-000000000000", "quantity": 10001},
    ],
)
async def test_invalid_quantities_and_bodies_are_422(
    client, session_maker, body
) -> None:
    headers = await buyer(client, session_maker)
    assert (
        await client.post("/api/cart/items", json=body, headers=headers)
    ).status_code == 422


async def test_client_supplied_prices_and_identity_are_rejected(
    client, session_maker
) -> None:
    _, _, pid = await world(session_maker)
    headers = await buyer(client, session_maker)
    for extra in ({"price": "1.00"}, {"user_id": "x"}, {"total": "1.00"}):
        response = await client.post(
            "/api/cart/items",
            json={"product_id": str(pid), "quantity": 1, **extra},
            headers=headers,
        )
        assert response.status_code == 422


async def test_unavailable_products_cannot_be_added(client, session_maker) -> None:
    _, _, pid = await world(session_maker)
    headers = await buyer(client, session_maker)
    for status in (ProductStatus.ARCHIVED, ProductStatus.DRAFT):
        await set_product(session_maker, pid, status=status)
        assert (await add(client, headers, pid)).status_code == 404
    await set_product(session_maker, pid, status=ProductStatus.ACTIVE, stock=0)
    sold_out = await add(client, headers, pid)
    assert sold_out.status_code == 409 and sold_out.json()["detail"] == "Out of stock"
    assert (
        await add(client, headers, "00000000-0000-0000-0000-000000000000")
    ).status_code == 404


async def test_inactive_category_hides_the_product(client, session_maker) -> None:
    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker, is_active=False)
    pid = await make_fixed(session_maker, seller.id, category.id)
    headers = await buyer(client, session_maker)
    assert (await add(client, headers, pid)).status_code == 404


async def test_auction_and_own_listing_are_rejected(client, session_maker) -> None:
    seller, category, pid = await world(session_maker)
    auction = await make_auction(session_maker, seller.id, category.id)
    headers = await buyer(client, session_maker)
    response = await add(client, headers, auction)
    assert response.status_code == 409
    assert "Auction listings" in response.json()["detail"]
    own = await sign_in(
        client, session_maker, "seller@example.com", (RoleName.SELLER, RoleName.BUYER)
    )
    mine = await add(client, own, pid)
    assert mine.status_code == 409 and "your own" in mine.json()["detail"]


async def test_carts_are_private_to_their_owner(client, session_maker) -> None:
    _, _, pid = await world(session_maker)
    alice = await buyer(client, session_maker, "alice@example.com")
    item_id = (await add(client, alice, pid)).json()["items"][0]["id"]
    bob = await buyer(client, session_maker, "bob@example.com")
    assert (await client.get("/api/cart")).json()["items"] == []
    patched = await client.patch(
        f"/api/cart/items/{item_id}", json={"quantity": 2}, headers=bob
    )
    deleted = await client.delete(f"/api/cart/items/{item_id}", headers=bob)
    assert patched.status_code == deleted.status_code == 404
    await client.delete("/api/cart", headers=bob)  # bob clearing his own cart
    await buyer(client, session_maker, "alice@example.com")
    assert len((await client.get("/api/cart")).json()["items"]) == 1


async def test_authentication_role_and_csrf(client, session_maker) -> None:
    _, _, pid = await world(session_maker)
    client.cookies.clear()
    assert (await client.get("/api/cart")).status_code == 401
    assert (await add(client, {}, pid)).status_code == 401
    admin = await sign_in(client, session_maker, "a@example.com", (RoleName.ADMIN,))
    assert (await client.get("/api/cart")).status_code == 403  # no BUYER role
    assert (await add(client, admin, pid)).status_code == 403
    await buyer(client, session_maker)
    assert (await add(client, {}, pid)).status_code == 403  # missing CSRF token
    assert (
        await client.delete("/api/cart", headers={"X-CSRF-Token": "bad"})
    ).status_code == 403


async def test_cart_flags_lines_that_became_unavailable_or_changed(
    client, session_maker
) -> None:
    _, _, pid = await world(session_maker, price="100.00", stock=5)
    headers = await buyer(client, session_maker)
    await add(client, headers, pid, 3)
    await set_product(session_maker, pid, price="120.00", stock=2)
    item = (await client.get("/api/cart")).json()["items"][0]
    assert item["unit_price"] == "120.00"  # prices are never frozen in the cart
    assert item["available"] is False and item["issue"] == "Only 2 in stock"
    await set_product(session_maker, pid, status=ProductStatus.ARCHIVED)
    body = (await client.get("/api/cart")).json()
    assert body["items"][0]["issue"] == "This product is no longer available"
    assert body["can_checkout"] is False and body["subtotal"] == "0.00"
