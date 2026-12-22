import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.security import (
    JWT_ALGORITHM,
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

SECRET = get_settings().jwt_secret_key.get_secret_value()


def _encode(payload: dict, key: str = SECRET, algorithm: str = JWT_ALGORITHM) -> str:
    return jwt.encode(payload, key, algorithm=algorithm)


def _payload(**overrides: object) -> dict:
    now = datetime.now(UTC)
    base = {
        "sub": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": "abc",
        "ver": 0,
    }
    return base | overrides


def test_password_is_hashed_with_argon2_and_verifies() -> None:
    hashed = hash_password("CorrectHorse-9")
    assert hashed.startswith("$argon2")
    assert "CorrectHorse-9" not in hashed
    assert verify_password("CorrectHorse-9", hashed)
    assert not verify_password("wrong-password", hashed)


def test_same_password_gets_different_salts() -> None:
    assert hash_password("CorrectHorse-9") != hash_password("CorrectHorse-9")


def test_token_round_trip_contains_required_claims() -> None:
    user_id = uuid.uuid4()
    claims = decode_access_token(create_access_token(user_id, 3))
    assert claims.sub == user_id
    assert claims.ver == 3
    assert claims.jti
    assert timedelta(minutes=29) < claims.exp - claims.iat <= timedelta(minutes=30)


def test_each_token_has_unique_jti() -> None:
    user_id = uuid.uuid4()
    first = decode_access_token(create_access_token(user_id, 0))
    second = decode_access_token(create_access_token(user_id, 0))
    assert first.jti != second.jti


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-jwt",
        _encode(_payload(exp=datetime.now(UTC) - timedelta(minutes=1))),
        _encode(_payload(), key="a-different-secret-key-of-32-characters!!"),
        _encode(_payload(), key=SECRET * 2, algorithm="HS512"),
        _encode(_payload(sub="not-a-uuid")),
        _encode(_payload(ver="1")),
        _encode(_payload(ver=True)),
    ],
    ids=[
        "empty",
        "malformed",
        "expired",
        "bad-signature",
        "wrong-algorithm",
        "bad-sub",
        "str-ver",
        "bool-ver",
    ],
)
def test_invalid_tokens_are_rejected(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


@pytest.mark.parametrize("missing", ["sub", "exp", "iat", "jti", "ver"])
def test_token_missing_a_required_claim_is_rejected(missing: str) -> None:
    payload = _payload()
    del payload[missing]
    with pytest.raises(InvalidTokenError):
        decode_access_token(_encode(payload))


def test_unsigned_alg_none_token_is_rejected() -> None:
    token = jwt.encode(_payload(), key=None, algorithm="none")
    with pytest.raises(InvalidTokenError):
        decode_access_token(token)


def _settings(**overrides: object) -> Settings:
    values = {
        "database_url": "postgresql+asyncpg://u:p@localhost/db",
        "jwt_secret_key": SECRET,
    }
    return Settings(_env_file=None, **(values | overrides))  # type: ignore[arg-type]


def test_samesite_none_requires_secure_cookies() -> None:
    with pytest.raises(ValidationError):
        _settings(cookie_samesite="none", cookie_secure=False)
    assert (
        _settings(cookie_samesite="none", cookie_secure=True).cookie_samesite == "none"
    )


def test_unsupported_samesite_value_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _settings(cookie_samesite="bogus")


def test_short_jwt_secret_is_rejected_without_echoing_it() -> None:
    with pytest.raises(ValidationError) as error:
        _settings(jwt_secret_key="short-secret")
    assert "short-secret" not in str(error.value)
