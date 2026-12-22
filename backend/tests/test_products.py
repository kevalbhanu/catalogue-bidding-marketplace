import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models import RoleName
from tests.helpers import (
    auction_payload,
    create_user,
    insert_product,
    make_category,
    product_payload,
    sign_in,
)

SELLER = (RoleName.SELLER,)


@pytest.fixture
async def category(session_maker: async_sessionmaker[AsyncSession]):
    return await make_category(session_maker, "Electronics")


async def _create(client, headers, payload, expected=201):
    response = await client.post("/api/products", json=payload, headers=headers)
    assert response.status_code == expected, response.text
    return response.json()


# ------------------------------------------------------------------- creation
async def test_seller_creates_fixed_price_product_as_draft(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    body = await _create(
        client,
        headers,
        product_payload(category.id, specifications={"Brand": "Acme", "Year": 1975}),
    )
    assert body["status"] == "DRAFT"
    assert body["price"] == "99.50"
    assert body["starting_price"] is None
    assert body["specifications"] == {"Brand": "Acme", "Year": 1975}
    assert body["category"]["slug"] == "electronics"
    assert body["images"] == []
    assert body["slug"].startswith("vintage-camera-")


async def test_seller_creates_auction_product(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    body = await _create(
        client,
        headers,
        auction_payload(category.id, reserve_price="80.00", buy_now_price="200.00"),
    )
    assert body["listing_type"] == "AUCTION"
    assert body["starting_price"] == "50.00"
    assert body["price"] is None
    assert body["reserve_price"] == "80.00"
    assert body["status"] == "DRAFT"


@pytest.mark.parametrize(
    "overrides",
    [
        {"price": None},  # fixed price needs a price
        {"price": "0"},
        {"price": "-5"},
        {"price": "1.234"},  # more than two decimals
        {"price": "abc"},
        {"starting_price": "5.00"},  # forbidden on fixed price
        {"reserve_price": "5.00"},
        {"buy_now_price": "5.00"},
        {"auction_end_at": "2030-01-01T00:00:00Z"},
        {"stock": 0},
        {"stock": -1},
        {"stock": 1.5},
        {"title": "   "},
        {"title": "x" * 201},
        {"description": ""},
        {"listing_type": "BARTER"},
        {"seller_id": str(uuid.uuid4())},  # ownership cannot be supplied
        {"status": "ACTIVE"},  # new products are always drafts
        {"slug": "chosen-slug"},
    ],
)
async def test_invalid_fixed_price_payloads_are_rejected(
    client: AsyncClient, session_maker, category, overrides
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    await _create(client, headers, product_payload(category.id, **overrides), 422)


@pytest.mark.parametrize(
    "overrides",
    [
        {"starting_price": None},
        {"starting_price": "0"},
        {"price": "10.00"},
        {"auction_start_at": None},
        {"auction_end_at": None},
        {"reserve_price": "10.00"},  # below the 50.00 starting price
        {"buy_now_price": "50.00"},  # must be above the starting price
        {"buy_now_price": "10.00"},
        {
            "auction_start_at": "2030-01-02T00:00:00Z",
            "auction_end_at": "2030-01-01T00:00:00Z",
        },
        {
            "auction_start_at": "2030-01-01T00:00:00Z",
            "auction_end_at": "2030-01-01T00:00:00Z",
        },
        {"auction_end_at": "2030-01-01T00:00:00"},  # naive datetime
    ],
)
async def test_invalid_auction_payloads_are_rejected(
    client: AsyncClient, session_maker, category, overrides
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    await _create(client, headers, auction_payload(category.id, **overrides), 422)


async def test_unknown_and_inactive_categories_are_rejected(
    client: AsyncClient, session_maker
) -> None:
    inactive = await make_category(session_maker, "Old", is_active=False)
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    await _create(client, headers, product_payload(inactive.id), 422)
    await _create(client, headers, product_payload(uuid.uuid4()), 422)


async def test_buyer_and_anonymous_cannot_create_products(
    client: AsyncClient, session_maker, category
) -> None:
    payload = product_payload(category.id)
    assert (await client.post("/api/products", json=payload)).status_code == 401
    headers = await sign_in(client, session_maker, "b@example.com", (RoleName.BUYER,))
    await _create(client, headers, payload, 403)
    admin = await sign_in(client, session_maker, "a@example.com", (RoleName.ADMIN,))
    await _create(client, admin, payload, 403)  # creation is seller-only


async def test_product_writes_require_csrf(
    client: AsyncClient, session_maker, category
) -> None:
    await sign_in(client, session_maker, "s@example.com", SELLER)
    response = await client.post("/api/products", json=product_payload(category.id))
    assert response.status_code == 403


async def test_seller_id_always_comes_from_the_session(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    me = (await client.get("/api/auth/me")).json()
    body = await _create(client, headers, product_payload(category.id))
    assert body["seller_id"] == me["id"]


# --------------------------------------------------------- update / lifecycle
async def test_seller_updates_and_publishes_own_product(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    response = await client.patch(
        url, json={"title": "New title", "price": "120.00"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["title"] == "New title"
    assert response.json()["slug"] == product["slug"]  # slug is stable
    published = await client.patch(url, json={"status": "ACTIVE"}, headers=headers)
    assert published.json()["status"] == "ACTIVE"
    assert (await client.get(url)).status_code == 200  # now public


async def test_patch_cannot_change_owner_or_unknown_fields(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    for body in (
        {"seller_id": str(uuid.uuid4())},
        {"slug": "x"},
        {"title": None},
        {"stock": 0},
    ):
        assert (await client.patch(url, json=body, headers=headers)).status_code == 422


async def test_switching_listing_type_requires_consistent_fields(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    assert (
        await client.patch(url, json={"listing_type": "AUCTION"}, headers=headers)
    ).status_code == 422
    auction = auction_payload(category.id)
    switched = await client.patch(
        url,
        json={
            "listing_type": "AUCTION",
            "price": None,
            "starting_price": "50.00",
            "auction_start_at": auction["auction_start_at"],
            "auction_end_at": auction["auction_end_at"],
        },
        headers=headers,
    )
    assert switched.status_code == 200
    assert switched.json()["price"] is None


async def test_cannot_publish_invalid_listings(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    past = datetime.now(UTC) - timedelta(days=1)
    ended = await _create(
        client,
        headers,
        product_payload(
            category.id,
            listing_type="AUCTION",
            price=None,
            starting_price="5.00",
            auction_start_at=(past - timedelta(days=2)).isoformat(),
            auction_end_at=past.isoformat(),
        ),
    )
    response = await client.patch(
        f"/api/products/{ended['id']}", json={"status": "ACTIVE"}, headers=headers
    )
    assert response.status_code == 422
    assert "ended" in response.json()["detail"]
    # a category deactivated after the draft was made blocks publishing too
    other = await make_category(session_maker, "Gone")
    draft = await _create(client, headers, product_payload(other.id))
    async with session_maker() as session:
        await session.execute(
            text("UPDATE categories SET is_active = false WHERE name = 'Gone'")
        )
        await session.commit()
    blocked = await client.patch(
        f"/api/products/{draft['id']}", json={"status": "ACTIVE"}, headers=headers
    )
    assert blocked.status_code == 422


async def test_status_transitions_are_restricted(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    await client.patch(url, json={"status": "ARCHIVED"}, headers=headers)
    # archived products cannot jump straight back to ACTIVE
    assert (
        await client.patch(url, json={"status": "ACTIVE"}, headers=headers)
    ).status_code == 422
    restored = await client.patch(url, json={"status": "DRAFT"}, headers=headers)
    assert restored.json()["status"] == "DRAFT"


async def test_delete_archives_instead_of_removing(
    client: AsyncClient, session_maker, engine: AsyncEngine, category
) -> None:
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    first = await client.delete(url, headers=headers)
    assert first.status_code == 200 and first.json()["status"] == "ARCHIVED"
    assert (await client.delete(url, headers=headers)).status_code == 200  # idempotent
    async with engine.connect() as connection:
        remaining = await connection.scalar(text("SELECT count(*) FROM products"))
    assert remaining == 1
    assert (await client.get(url)).status_code == 404  # hidden from the public


# ------------------------------------------------------------------ ownership
async def test_seller_cannot_touch_another_sellers_product(
    client: AsyncClient, session_maker, category
) -> None:
    owner = await sign_in(client, session_maker, "owner@example.com", SELLER)
    product = await _create(client, owner, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    other = await sign_in(client, session_maker, "other@example.com", SELLER)
    assert (await client.get(f"{url}/manage")).status_code == 404
    assert (
        await client.patch(url, json={"title": "Hijack"}, headers=other)
    ).status_code == 404
    assert (await client.delete(url, headers=other)).status_code == 404
    await sign_in(client, session_maker, "owner@example.com", SELLER)
    assert (await client.get(f"{url}/manage")).json()["title"] == "Vintage Camera"


async def test_buyer_cannot_edit_archive_or_manage(
    client: AsyncClient, session_maker, category
) -> None:
    owner = await sign_in(client, session_maker, "owner@example.com", SELLER)
    product = await _create(client, owner, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    buyer = await sign_in(client, session_maker, "b@example.com", (RoleName.BUYER,))
    assert (
        await client.patch(url, json={"title": "x"}, headers=buyer)
    ).status_code == 403
    assert (await client.delete(url, headers=buyer)).status_code == 403
    assert (await client.get(f"{url}/manage")).status_code == 403
    assert (await client.get("/api/seller/products")).status_code == 403


async def test_admin_can_manage_any_product(
    client: AsyncClient, session_maker, category
) -> None:
    owner = await sign_in(client, session_maker, "owner@example.com", SELLER)
    product = await _create(client, owner, product_payload(category.id))
    url = f"/api/products/{product['id']}"
    admin = await sign_in(client, session_maker, "admin@example.com", (RoleName.ADMIN,))
    assert (await client.get(f"{url}/manage")).status_code == 200
    updated = await client.patch(
        url, json={"title": "Edited by admin", "status": "ACTIVE"}, headers=admin
    )
    assert updated.status_code == 200
    assert updated.json()["seller_id"] == product["seller_id"]  # owner unchanged
    assert (await client.delete(url, headers=admin)).json()["status"] == "ARCHIVED"


async def test_seller_dashboard_lists_only_own_products_with_status_filter(
    client: AsyncClient, session_maker, category
) -> None:
    mine = await sign_in(client, session_maker, "mine@example.com", SELLER)
    first = await _create(client, mine, product_payload(category.id, title="Mine A"))
    await _create(client, mine, product_payload(category.id, title="Mine B"))
    await client.patch(
        f"/api/products/{first['id']}", json={"status": "ACTIVE"}, headers=mine
    )
    other = await sign_in(client, session_maker, "other@example.com", SELLER)
    await _create(client, other, product_payload(category.id, title="Theirs"))
    await sign_in(client, session_maker, "mine@example.com", SELLER)
    everything = (await client.get("/api/seller/products")).json()
    assert everything["total"] == 2
    assert {i["title"] for i in everything["items"]} == {"Mine A", "Mine B"}
    active = (await client.get("/api/seller/products?status=ACTIVE")).json()
    assert [i["title"] for i in active["items"]] == ["Mine A"]
    assert (await client.get("/api/seller/products?status=NOPE")).status_code == 422


# ----------------------------------------------------------- public visibility
async def test_drafts_and_archived_are_hidden_from_public_catalogue(
    client: AsyncClient, session_maker, category
) -> None:
    seller = await create_user(session_maker, "s@example.com", SELLER)
    live = await insert_product(session_maker, seller.id, category.id, title="Live")
    draft = await insert_product(
        session_maker, seller.id, category.id, title="Draft", status="DRAFT"
    )
    archived = await insert_product(
        session_maker, seller.id, category.id, title="Gone", status="ARCHIVED"
    )
    listing = (await client.get("/api/products")).json()
    assert [i["title"] for i in listing["items"]] == ["Live"]
    assert (await client.get(f"/api/products/{live.id}")).status_code == 200
    assert (await client.get(f"/api/products/{draft.id}")).status_code == 404
    assert (await client.get(f"/api/products/{archived.id}")).status_code == 404
    assert (await client.get(f"/api/products/{uuid.uuid4()}")).status_code == 404
    assert (await client.get("/api/products/not-a-uuid")).status_code == 422


async def test_products_in_inactive_categories_are_hidden_but_manageable(
    client: AsyncClient, session_maker
) -> None:
    category = await make_category(session_maker, "Shaky")
    headers = await sign_in(client, session_maker, "s@example.com", SELLER)
    product = await _create(client, headers, product_payload(category.id))
    await client.patch(
        f"/api/products/{product['id']}", json={"status": "ACTIVE"}, headers=headers
    )
    async with session_maker() as session:
        await session.execute(text("UPDATE categories SET is_active = false"))
        await session.commit()
    assert (await client.get("/api/products")).json()["total"] == 0
    assert (await client.get(f"/api/products/{product['id']}")).status_code == 404
    manage = await client.get(f"/api/products/{product['id']}/manage")
    assert manage.status_code == 200  # still reachable by its seller
    assert manage.json()["category"]["slug"] == "shaky"
    assert (await client.get("/api/seller/products")).json()["total"] == 1


async def test_public_detail_does_not_leak_private_data(
    client: AsyncClient, session_maker, category
) -> None:
    headers = await sign_in(client, session_maker, "secret-seller@example.com", SELLER)
    product = await _create(
        client, headers, auction_payload(category.id, reserve_price="90.00")
    )
    await client.patch(
        f"/api/products/{product['id']}", json={"status": "ACTIVE"}, headers=headers
    )
    client.cookies.clear()
    response = await client.get(f"/api/products/{product['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["seller_name"] == "Test User"
    assert body["has_reserve_price"] is True
    for forbidden in ("reserve_price", "seller_id", "status"):
        assert forbidden not in body
    raw = response.text
    for secret in ("secret-seller@example.com", "hashed_password", "argon2", "token"):
        assert secret not in raw
