from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.config import Settings, get_settings
from app.core.dependencies import (
    CurrentUser,
    DbSession,
    TokenClaimsDep,
    verify_csrf,
)
from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    create_csrf_token,
    decode_access_token,
)
from app.schemas.auth import (
    AuthResponse,
    CsrfResponse,
    MessageResponse,
    UserLogin,
    UserRegister,
    UserResponse,
)
from app.services import auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])

SettingsDep = Annotated[Settings, Depends(get_settings)]


def _set_cookie(
    response: Response, settings: Settings, name: str, value: str, *, http_only: bool
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=settings.jwt_access_token_expire_minutes * 60,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=http_only,
        samesite=settings.cookie_samesite,
    )


def _delete_cookie(
    response: Response, settings: Settings, name: str, *, http_only: bool
) -> None:
    # Attributes must match those used when setting, or browsers keep the cookie.
    response.delete_cookie(
        name,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=http_only,
        samesite=settings.cookie_samesite,
    )


@router.post(
    "/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED
)
async def register(data: UserRegister, db: DbSession) -> AuthResponse:
    try:
        user = await auth_service.register_user(db, data)
    except auth_service.EmailAlreadyRegisteredError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Email is already registered"
        ) from None
    return AuthResponse(
        message="Registration successful", user=UserResponse.model_validate(user)
    )


@router.post("/login", response_model=AuthResponse)
async def login(
    data: UserLogin, response: Response, db: DbSession, settings: SettingsDep
) -> AuthResponse:
    try:
        user, token = await auth_service.authenticate(db, data)
    except auth_service.InvalidCredentialsError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid email or password"
        ) from None
    _set_cookie(response, settings, ACCESS_COOKIE_NAME, token, http_only=True)
    # Readable by JS on purpose: the client echoes it in the X-CSRF-Token header.
    _set_cookie(
        response,
        settings,
        CSRF_COOKIE_NAME,
        create_csrf_token(decode_access_token(token)),
        http_only=False,
    )
    return AuthResponse(
        message="Login successful", user=UserResponse.model_validate(user)
    )


@router.get("/csrf", response_model=CsrfResponse)
async def csrf(
    _user: CurrentUser,
    claims: TokenClaimsDep,
    response: Response,
    settings: SettingsDep,
) -> CsrfResponse:
    """Issue a CSRF token bound to the current session (needs the access cookie)."""
    token = create_csrf_token(claims)
    _set_cookie(response, settings, CSRF_COOKIE_NAME, token, http_only=False)
    return CsrfResponse(csrf_token=token)


@router.post("/logout", response_model=MessageResponse)
async def logout(
    current_user: CurrentUser,  # authenticate first: anonymous callers get 401, not 403
    _csrf: Annotated[None, Depends(verify_csrf)],
    response: Response,
    db: DbSession,
    settings: SettingsDep,
) -> MessageResponse:
    await auth_service.logout_user(db, current_user)
    _delete_cookie(response, settings, ACCESS_COOKIE_NAME, http_only=True)
    _delete_cookie(response, settings, CSRF_COOKIE_NAME, http_only=False)
    return MessageResponse(message="Logout successful")


@router.get("/me", response_model=UserResponse)
async def me(current_user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(current_user)
