import uuid

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import RoleName
from tests.helpers import insert_product, make_category, sign_in

ADMIN = (RoleName.ADMIN,)


async def test_public_lists_only_active_categories_ordered_by_name(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await make_category(session_maker, "Toys")
    await make_category(session_maker, "Books")
    await make_category(session_maker, "Hidden", is_active=False)
    response = await client.get("/api/categories")
    assert response.status_code == 200
    assert [c["name"] for c in response.json()] == ["Books", "Toys"]
    assert set(response.json()[0]) == {"id", "name", "slug", "description"}


async def test_get_category_by_slug_and_inactive_is_404(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await make_category(session_maker, "Books")
    await make_category(session_maker, "Hidden", is_active=False)
    assert (await client.get("/api/categories/books")).json()["name"] == "Books"
    assert (await client.get("/api/categories/hidden")).status_code == 404
    assert (await client.get("/api/categories/missing")).status_code == 404


async def test_admin_creates_category_with_generated_slug(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    response = await client.post(
        "/api/categories",
        json={"name": "  Home & Garden  ", "description": "Things"},
        headers=headers,
    )
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Home & Garden"
    assert body["slug"] == "home-garden"
    assert body["is_active"] is True


async def test_explicit_slug_is_normalized(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    response = await client.post(
        "/api/categories",
        json={"name": "Café", "slug": "Café  Au Lait!"},
        headers=headers,
    )
    assert response.json()["slug"] == "cafe-au-lait"
    bad = await client.post(
        "/api/categories", json={"name": "X", "slug": "!!!"}, headers=headers
    )
    assert bad.status_code == 422


async def test_duplicate_name_or_slug_is_rejected(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    await client.post("/api/categories", json={"name": "Books"}, headers=headers)
    same_name = await client.post(
        "/api/categories", json={"name": "bOOks", "slug": "other"}, headers=headers
    )
    same_slug = await client.post(
        "/api/categories", json={"name": "Other", "slug": "books"}, headers=headers
    )
    assert same_name.status_code == 409
    assert same_slug.status_code == 409


async def test_admin_updates_category_and_slug_uniqueness_is_checked(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    books = (
        await client.post("/api/categories", json={"name": "Books"}, headers=headers)
    ).json()
    await client.post("/api/categories", json={"name": "Toys"}, headers=headers)
    url = f"/api/categories/{books['id']}"
    ok = await client.patch(
        url, json={"description": "Read", "is_active": False}, headers=headers
    )
    assert ok.status_code == 200
    assert ok.json()["is_active"] is False and ok.json()["description"] == "Read"
    assert (
        await client.patch(url, json={"slug": "toys"}, headers=headers)
    ).status_code == 409
    assert (
        await client.patch(url, json={"name": None}, headers=headers)
    ).status_code == 422
    assert (
        await client.patch(f"/api/categories/{uuid.uuid4()}", json={}, headers=headers)
    ).status_code == 404


async def test_non_admins_cannot_manage_categories(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    category = await make_category(session_maker, "Books")
    assert (await client.post("/api/categories", json={"name": "A"})).status_code == 401
    for email, role in (
        ("b@example.com", RoleName.BUYER),
        ("s@example.com", RoleName.SELLER),
    ):
        headers = await sign_in(client, session_maker, email, (role,))
        assert (
            await client.post("/api/categories", json={"name": "A"}, headers=headers)
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/categories/{category.id}", json={"name": "Z"}, headers=headers
            )
        ).status_code == 403
        assert (
            await client.delete(f"/api/categories/{category.id}", headers=headers)
        ).status_code == 403
        assert (await client.get("/api/admin/categories")).status_code == 403


async def test_category_writes_require_csrf(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, session_maker, "admin@example.com", ADMIN)
    response = await client.post("/api/categories", json={"name": "Books"})
    assert response.status_code == 403


async def test_admin_list_includes_inactive(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await make_category(session_maker, "Hidden", is_active=False)
    await sign_in(client, session_maker, "admin@example.com", ADMIN)
    names = [c["name"] for c in (await client.get("/api/admin/categories")).json()]
    assert names == ["Hidden"]


async def test_category_with_products_cannot_be_deleted(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    from tests.helpers import create_user

    seller = await create_user(session_maker, "seller@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker, "Books")
    product = await insert_product(session_maker, seller.id, category.id)
    response = await client.delete(f"/api/categories/{category.id}", headers=headers)
    assert response.status_code == 409
    # The product survives the failed delete.
    assert (await client.get(f"/api/products/{product.id}")).status_code == 200


async def test_empty_category_can_be_deleted(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    headers = await sign_in(client, session_maker, "admin@example.com", ADMIN)
    category = await make_category(session_maker, "Books")
    assert (
        await client.delete(f"/api/categories/{category.id}", headers=headers)
    ).status_code == 204
    assert (await client.get("/api/categories/books")).status_code == 404
