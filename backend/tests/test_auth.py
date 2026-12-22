import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    TokenClaims,
    create_access_token,
    create_csrf_token,
    verify_csrf_token,
)
from app.main import app
from app.models import User
from tests.helpers import PASSWORD, create_user, login, set_cookie_headers

REGISTER = "/api/auth/register"
SECRET = get_settings().jwt_secret_key.get_secret_value()


def _payload(user_id: uuid.UUID, **overrides: object) -> dict:
    now = datetime.now(UTC)
    base = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": "x",
        "ver": 0,
    }
    return base | overrides


async def _register(client: AsyncClient, **overrides: object):
    body = {
        "full_name": "Example User",
        "email": "example@example.com",
        "password": PASSWORD,
    }
    return await client.post(REGISTER, json=body | overrides)


async def _db_user(session_maker: async_sessionmaker[AsyncSession], email: str) -> User:
    async with session_maker() as session:
        return (await session.scalars(select(User).where(User.email == email))).one()


# ---------------------------------------------------------------- registration
async def test_register_succeeds_with_201_and_buyer_role(client: AsyncClient) -> None:
    response = await _register(client)
    assert response.status_code == 201
    user = response.json()["user"]
    assert user["roles"] == ["BUYER"]
    assert user["email"] == "example@example.com"
    assert user["is_active"] is True


async def test_register_never_returns_secrets(client: AsyncClient) -> None:
    text = (await _register(client)).text
    for leaked in (PASSWORD, "hashed_password", "token_version", "$argon2"):
        assert leaked not in text


async def test_register_stores_argon2_hash_not_plaintext(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await _register(client)
    stored = (await _db_user(session_maker, "example@example.com")).hashed_password
    assert stored.startswith("$argon2")
    assert PASSWORD not in stored


async def test_register_duplicate_email_returns_409(client: AsyncClient) -> None:
    assert (await _register(client)).status_code == 201
    assert (await _register(client, email="EXAMPLE@example.com")).status_code == 409


async def test_register_normalizes_email(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    response = await _register(client, email="  MiXed.Case@Example.COM ")
    assert response.json()["user"]["email"] == "mixed.case@example.com"
    assert (
        await _db_user(session_maker, "mixed.case@example.com")
    ).email == "mixed.case@example.com"


@pytest.mark.parametrize("email", ["not-an-email", "", "a@", "@example.com"])
async def test_register_rejects_invalid_email(client: AsyncClient, email: str) -> None:
    assert (await _register(client, email=email)).status_code == 422


@pytest.mark.parametrize("password", ["short", "1234567", " " * 10, "x" * 129])
async def test_register_rejects_weak_password(
    client: AsyncClient, password: str
) -> None:
    assert (await _register(client, password=password)).status_code == 422


async def test_register_rejects_blank_full_name(client: AsyncClient) -> None:
    assert (await _register(client, full_name="   ")).status_code == 422


@pytest.mark.parametrize(
    "extra",
    [
        {"roles": ["ADMIN"]},
        {"role": "ADMIN"},
        {"roles": ["SELLER"]},
        {"is_admin": True},
    ],
)
async def test_register_cannot_assign_privileged_roles(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession], extra: dict
) -> None:
    response = await _register(client, **extra)
    assert response.status_code == 422  # unknown fields are forbidden outright
    async with session_maker() as session:
        assert (await session.scalars(select(User))).all() == []


async def test_concurrent_duplicate_registration_is_a_conflict_not_a_crash(
    client: AsyncClient,
) -> None:
    results = await asyncio.gather(*[_register(client) for _ in range(3)])
    assert sorted(r.status_code for r in results).count(201) == 1
    assert {r.status_code for r in results} <= {201, 409}


# ----------------------------------------------------------------------- login
async def test_login_succeeds_and_sets_httponly_cookie(client: AsyncClient) -> None:
    await _register(client)
    response = await login(client, "example@example.com")
    assert response.status_code == 200
    cookie = set_cookie_headers(response)[ACCESS_COOKIE_NAME].lower()
    assert "httponly" in cookie
    assert "path=/" in cookie
    assert "max-age=1800" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie
    assert "domain" not in cookie


async def test_login_token_is_not_in_json_body(client: AsyncClient) -> None:
    await _register(client)
    response = await login(client, "example@example.com")
    token = response.cookies[ACCESS_COOKIE_NAME]
    assert token not in response.text
    assert set(response.json()) == {"message", "user"}


async def test_login_cookie_follows_configuration(client: AsyncClient) -> None:
    await _register(client)
    configured = get_settings().model_copy(
        update={
            "cookie_secure": True,
            "cookie_samesite": "strict",
            "cookie_domain": "example.com",
        }
    )
    app.dependency_overrides[get_settings] = lambda: configured
    response = await login(client, "example@example.com")
    cookie = set_cookie_headers(response)[ACCESS_COOKIE_NAME].lower()
    assert "secure" in cookie
    assert "samesite=strict" in cookie
    assert "domain=example.com" in cookie


async def test_login_wrong_password_returns_generic_401(client: AsyncClient) -> None:
    await _register(client)
    wrong_password = await login(client, "example@example.com", "WrongPassword1")
    unknown_email = await login(client, "nobody@example.com")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()
    assert ACCESS_COOKIE_NAME not in wrong_password.headers.get("set-cookie", "")


async def test_inactive_user_cannot_log_in(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    await create_user(session_maker, "inactive@example.com", is_active=False)
    assert (await login(client, "inactive@example.com")).status_code == 401


# -------------------------------------------------------------- authentication
async def test_me_returns_current_user_with_roles(client: AsyncClient) -> None:
    await _register(client)
    await login(client, "example@example.com")
    response = await client.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json()["email"] == "example@example.com"
    assert response.json()["roles"] == ["BUYER"]
    assert "token_version" not in response.text


async def test_me_without_cookie_is_401(client: AsyncClient) -> None:
    assert (await client.get("/api/auth/me")).status_code == 401


async def _me_with_token(client: AsyncClient, token: str):
    client.cookies.clear()
    client.cookies.set(ACCESS_COOKIE_NAME, token)
    return await client.get("/api/auth/me")


async def test_me_rejects_malformed_token(client: AsyncClient) -> None:
    assert (await _me_with_token(client, "garbage.token.value")).status_code == 401


async def test_me_rejects_expired_token(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session_maker)
    expired = jwt.encode(
        _payload(user.id, exp=datetime.now(UTC) - timedelta(seconds=5)), SECRET, "HS256"
    )
    assert (await _me_with_token(client, expired)).status_code == 401


async def test_me_rejects_incorrect_signature(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session_maker)
    forged = jwt.encode(
        _payload(user.id), "another-secret-that-is-32-chars-long!!", "HS256"
    )
    assert (await _me_with_token(client, forged)).status_code == 401


async def test_me_rejects_token_of_deactivated_user(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session_maker)
    token = create_access_token(user.id, user.token_version)
    assert (await _me_with_token(client, token)).status_code == 200
    async with session_maker() as session:
        (await session.get(User, user.id)).is_active = False
        await session.commit()
    assert (await _me_with_token(client, token)).status_code == 401


async def test_me_rejects_outdated_token_version(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    user = await create_user(session_maker)
    assert (
        await _me_with_token(
            client, create_access_token(user.id, user.token_version + 1)
        )
    ).status_code == 401


async def test_me_rejects_token_for_unknown_user(client: AsyncClient) -> None:
    assert (
        await _me_with_token(client, create_access_token(uuid.uuid4(), 0))
    ).status_code == 401


# --------------------------------------------------------------------- logout
async def _logged_in(client: AsyncClient) -> str:
    await _register(client)
    await login(client, "example@example.com")
    return (await client.get("/api/auth/csrf")).json()["csrf_token"]


async def test_logout_succeeds_clears_cookie_and_bumps_token_version(
    client: AsyncClient, session_maker: async_sessionmaker[AsyncSession]
) -> None:
    csrf = await _logged_in(client)
    before = (await _db_user(session_maker, "example@example.com")).token_version
    response = await client.post("/api/auth/logout", headers={CSRF_HEADER_NAME: csrf})
    assert response.status_code == 200
    cleared = set_cookie_headers(response)
    assert (
        ACCESS_COOKIE_NAME in cleared
        and "max-age=0" in cleared[ACCESS_COOKIE_NAME].lower()
    )
    assert "httponly" in cleared[ACCESS_COOKIE_NAME].lower()
    assert CSRF_COOKIE_NAME in cleared
    assert (
        await _db_user(session_maker, "example@example.com")
    ).token_version == before + 1


async def test_old_token_cannot_authenticate_after_logout(client: AsyncClient) -> None:
    csrf = await _logged_in(client)
    old_token = client.cookies[ACCESS_COOKIE_NAME]
    await client.post("/api/auth/logout", headers={CSRF_HEADER_NAME: csrf})
    assert (await _me_with_token(client, old_token)).status_code == 401


async def test_unauthenticated_logout_is_rejected(client: AsyncClient) -> None:
    assert (await client.post("/api/auth/logout")).status_code == 401


# ----------------------------------------------------------------------- CSRF
async def test_logout_without_csrf_header_is_forbidden_and_keeps_session(
    client: AsyncClient,
) -> None:
    await _logged_in(client)
    assert (await client.post("/api/auth/logout")).status_code == 403
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_logout_with_mismatched_csrf_is_forbidden(client: AsyncClient) -> None:
    await _logged_in(client)
    response = await client.post(
        "/api/auth/logout", headers={CSRF_HEADER_NAME: "forged-token"}
    )
    assert response.status_code == 403


async def test_csrf_endpoint_requires_authentication(client: AsyncClient) -> None:
    assert (await client.get("/api/auth/csrf")).status_code == 401


async def test_csrf_endpoint_issues_readable_cookie_matching_body(
    client: AsyncClient,
) -> None:
    await _register(client)
    await login(client, "example@example.com")
    response = await client.get("/api/auth/csrf")
    cookie = set_cookie_headers(response)[CSRF_COOKIE_NAME].lower()
    assert "httponly" not in cookie  # the client must be able to read it
    assert client.cookies[CSRF_COOKIE_NAME] == response.json()["csrf_token"]


async def test_login_sets_session_bound_csrf_cookie(client: AsyncClient) -> None:
    await _register(client)
    await login(client, "example@example.com")
    token = client.cookies[CSRF_COOKIE_NAME]
    response = await client.post("/api/auth/logout", headers={CSRF_HEADER_NAME: token})
    assert response.status_code == 200


async def test_planted_csrf_cookie_and_header_pair_is_rejected(
    client: AsyncClient,
) -> None:
    """Cookie tossing: attacker sets cookie=X and sends header=X with a random X."""
    await _logged_in(client)
    client.cookies.set(CSRF_COOKIE_NAME, "attacker-value")
    response = await client.post(
        "/api/auth/logout", headers={CSRF_HEADER_NAME: "attacker-value"}
    )
    assert response.status_code == 403
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_csrf_token_from_another_session_is_rejected(
    client: AsyncClient,
) -> None:
    """An attacker's own valid token cannot be planted on a victim's session."""
    await _register(client)
    await login(client, "example@example.com")
    attacker_token = (await client.get("/api/auth/csrf")).json()["csrf_token"]
    await login(client, "example@example.com")  # new session, new jti
    client.cookies.set(CSRF_COOKIE_NAME, attacker_token)
    response = await client.post(
        "/api/auth/logout", headers={CSRF_HEADER_NAME: attacker_token}
    )
    assert response.status_code == 403
    assert (await client.get("/api/auth/me")).status_code == 200


def _claims(jti: str = "jti-1", ttl: int = 600) -> TokenClaims:
    now = datetime.now(UTC)
    return TokenClaims(
        sub=uuid.uuid4(),
        ver=0,
        jti=jti,
        iat=now,
        exp=now + timedelta(seconds=ttl),
    )


def test_csrf_token_round_trip_and_uniqueness() -> None:
    claims = _claims()
    token = create_csrf_token(claims)
    assert verify_csrf_token(token, claims)
    assert create_csrf_token(claims) != token


def test_csrf_token_bound_to_jti() -> None:
    token = create_csrf_token(_claims("jti-1"))
    assert not verify_csrf_token(token, _claims("jti-2"))


def test_csrf_token_expired_is_rejected() -> None:
    claims = _claims(ttl=-5)
    assert not verify_csrf_token(create_csrf_token(claims), claims)


def test_csrf_token_tampering_and_malformed_are_rejected() -> None:
    claims = _claims()
    exp, nonce, sig = create_csrf_token(claims).split(".")
    later = str(int(exp) + 3600)  # extend lifetime without re-signing
    bad = [
        f"{later}.{nonce}.{sig}",
        f"{exp}.{nonce}x.{sig}",
        f"{exp}.{nonce}.{'0' * len(sig)}",
        f"{exp}.{nonce}",
        f"{exp}.{nonce}.{sig}.extra",
        f"abc.{nonce}.{sig}",
        "",
        "....",
    ]
    assert not any(verify_csrf_token(t, claims) for t in bad)


async def test_cors_allows_credentials_for_frontend_origin_and_csrf_header(
    client: AsyncClient,
) -> None:
    response = await client.options(
        "/api/auth/logout",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": CSRF_HEADER_NAME,
        },
    )
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["access-control-allow-credentials"] == "true"
    assert (
        CSRF_HEADER_NAME.lower()
        in response.headers["access-control-allow-headers"].lower()
    )
