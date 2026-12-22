from collections.abc import AsyncIterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.dependencies import require_roles
from app.core.security import ACCESS_COOKIE_NAME, create_access_token
from app.db.session import get_db
from app.models import RoleName, User
from app.repositories import user_repository as users
from tests.helpers import create_user

BUYER, SELLER, ADMIN = RoleName.BUYER, RoleName.SELLER, RoleName.ADMIN

BuyerUser = Annotated[User, Depends(require_roles("BUYER"))]
AdminUser = Annotated[User, Depends(require_roles("ADMIN"))]
SellerOrAdminUser = Annotated[User, Depends(require_roles("SELLER", "ADMIN"))]


@pytest.fixture
async def roles_client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """A throwaway app exposing role-protected routes; production exposes none."""
    test_app = FastAPI()

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            yield session

    test_app.dependency_overrides[get_db] = override_get_db

    @test_app.get("/buyer")
    async def buyer_route(
        user: BuyerUser,
    ) -> dict[str, str]:
        return {"email": user.email}

    @test_app.get("/admin")
    async def admin_route(
        user: AdminUser,
    ) -> dict[str, str]:
        return {"email": user.email}

    @test_app.get("/seller-or-admin")
    async def seller_or_admin_route(
        user: SellerOrAdminUser,
    ) -> dict[str, str]:
        return {"email": user.email}

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://localhost"
    ) as client:
        yield client


def _as(user: User) -> dict[str, str]:
    return {
        "Cookie": f"{ACCESS_COOKIE_NAME}={create_access_token(user.id, user.token_version)}"
    }


async def test_buyer_can_access_buyer_route(
    roles_client: AsyncClient, session_maker
) -> None:
    user = await create_user(session_maker, roles=(BUYER,))
    assert (await roles_client.get("/buyer", headers=_as(user))).status_code == 200


async def test_buyer_cannot_access_admin_route(
    roles_client: AsyncClient, session_maker
) -> None:
    user = await create_user(session_maker, roles=(BUYER,))
    assert (await roles_client.get("/admin", headers=_as(user))).status_code == 403


async def test_admin_can_access_admin_route(
    roles_client: AsyncClient, session_maker
) -> None:
    user = await create_user(session_maker, roles=(ADMIN,))
    assert (await roles_client.get("/admin", headers=_as(user))).status_code == 200


async def test_user_with_multiple_roles_satisfies_either_allowed_role(
    roles_client: AsyncClient, session_maker
) -> None:
    buyer_seller = await create_user(
        session_maker, "a@example.com", roles=(BUYER, SELLER)
    )
    buyer_only = await create_user(session_maker, "b@example.com", roles=(BUYER,))
    assert (
        await roles_client.get("/seller-or-admin", headers=_as(buyer_seller))
    ).status_code == 200
    assert (
        await roles_client.get("/buyer", headers=_as(buyer_seller))
    ).status_code == 200
    assert (
        await roles_client.get("/seller-or-admin", headers=_as(buyer_only))
    ).status_code == 403


async def test_missing_authentication_returns_401(roles_client: AsyncClient) -> None:
    assert (await roles_client.get("/admin")).status_code == 401


async def test_missing_role_returns_403_not_401(
    roles_client: AsyncClient, session_maker
) -> None:
    user = await create_user(session_maker, roles=(BUYER,))
    response = await roles_client.get("/admin", headers=_as(user))
    assert response.status_code == 403
    assert response.json() == {"detail": "Insufficient permissions"}


# ---- repository role management (trusted-code path for granting roles)
async def test_assign_role_is_idempotent_and_remove_role_works(session_maker) -> None:
    user = await create_user(session_maker, roles=(BUYER,))
    async with session_maker() as session:
        await users.assign_role(session, user.id, SELLER)
        await users.assign_role(session, user.id, SELLER)  # duplicate is a no-op
        await session.commit()
        assert await users.get_user_roles(session, user.id) == ["BUYER", "SELLER"]
        await users.remove_role(session, user.id, SELLER)
        await session.commit()
        assert await users.get_user_roles(session, user.id) == ["BUYER"]


async def test_deleting_user_cascades_to_user_roles(session_maker) -> None:
    user = await create_user(session_maker, roles=(BUYER, SELLER))
    async with session_maker() as session:
        await session.delete(await session.get(User, user.id))
        await session.commit()
        assert await users.get_user_roles(session, user.id) == []
        assert (await session.scalars(select(User))).all() == []
