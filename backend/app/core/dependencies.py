import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    InvalidTokenError,
    TokenClaims,
    decode_access_token,
    verify_csrf_token,
)
from app.db.session import get_db
from app.models import User
from app.repositories import user_repository as users

DbSession = Annotated[AsyncSession, Depends(get_db)]


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")


async def get_token_claims(
    access_token: Annotated[str | None, Cookie(alias=ACCESS_COOKIE_NAME)] = None,
) -> TokenClaims:
    if not access_token:
        raise _unauthorized()
    try:
        return decode_access_token(access_token)
    except InvalidTokenError:
        raise _unauthorized() from None


TokenClaimsDep = Annotated[TokenClaims, Depends(get_token_claims)]


async def get_current_user(db: DbSession, claims: TokenClaimsDep) -> User:
    user = await users.get_by_id(db, claims.sub)
    if user is None or not user.is_active or user.token_version != claims.ver:
        raise _unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: str) -> Callable[..., Awaitable[User]]:
    """Dependency factory: the user must hold at least one of the given roles."""

    async def dependency(current_user: CurrentUser) -> User:
        if not {role.name for role in current_user.roles} & set(allowed_roles):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
        return current_user

    return dependency


async def verify_csrf(
    claims: TokenClaimsDep,
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE_NAME)] = None,
    csrf_header: Annotated[str | None, Header(alias=CSRF_HEADER_NAME)] = None,
) -> None:
    """Signed double-submit: cookie == header, and the token is bound to this session."""
    if (
        not csrf_cookie
        or not csrf_header
        or not secrets.compare_digest(csrf_cookie.encode(), csrf_header.encode())
        or not verify_csrf_token(csrf_header, claims)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF validation failed")


# Role + CSRF aliases for routers. Declare the role alias BEFORE CsrfProtected in a
# route signature so anonymous callers get 401 and wrong roles 403 before CSRF runs.
AdminUser = Annotated[User, Depends(require_roles("ADMIN"))]
BuyerUser = Annotated[User, Depends(require_roles("BUYER"))]
SellerUser = Annotated[User, Depends(require_roles("SELLER"))]
SellerOrAdminUser = Annotated[User, Depends(require_roles("SELLER", "ADMIN"))]
CsrfProtected = Annotated[None, Depends(verify_csrf)]
