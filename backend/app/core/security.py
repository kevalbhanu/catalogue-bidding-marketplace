import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings

JWT_ALGORITHM = "HS256"
ACCESS_COOKIE_NAME = "access_token"
CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
REQUIRED_CLAIMS = ["sub", "exp", "iat", "jti", "ver"]

_password_hash = PasswordHash.recommended()  # Argon2id
# Verified against when the email is unknown, so login timing does not reveal it.
DUMMY_PASSWORD_HASH = _password_hash.hash(secrets.token_urlsafe(16))


class InvalidTokenError(Exception):
    """The access token is malformed, expired, forged or lacks required claims."""


@dataclass(frozen=True)
class TokenClaims:
    sub: uuid.UUID
    ver: int
    jti: str
    iat: datetime
    exp: datetime


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    return _password_hash.verify(password, hashed_password)


def create_access_token(user_id: uuid.UUID, token_version: int) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_access_token_expire_minutes),
        "jti": uuid.uuid4().hex,
        "ver": token_version,
    }
    key = settings.jwt_secret_key.get_secret_value()
    return jwt.encode(payload, key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> TokenClaims:
    key = get_settings().jwt_secret_key.get_secret_value()
    try:
        # algorithms is pinned: the token's own "alg" header is never trusted.
        payload = jwt.decode(
            token,
            key,
            algorithms=[JWT_ALGORITHM],
            options={"require": REQUIRED_CLAIMS},
        )
        ver = payload["ver"]
        if not isinstance(ver, int) or isinstance(ver, bool):
            raise InvalidTokenError("invalid ver claim")
        return TokenClaims(
            sub=uuid.UUID(payload["sub"]),
            ver=ver,
            jti=str(payload["jti"]),
            iat=datetime.fromtimestamp(payload["iat"], UTC),
            exp=datetime.fromtimestamp(payload["exp"], UTC),
        )
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidTokenError("invalid access token") from exc


def _csrf_signature(jti: str, exp: str, nonce: str) -> str:
    key = get_settings().jwt_secret_key.get_secret_value().encode()
    message = f"csrf|{jti}|{exp}|{nonce}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def create_csrf_token(claims: TokenClaims) -> str:
    """Signed token bound to one access token (its jti) and expiring with it.

    Format: ``<exp>.<nonce>.<hmac>``. A cookie planted by an attacker (cookie
    tossing from a sibling subdomain) cannot be forged without the server
    secret, and a token minted for another session never matches this jti.
    """
    exp = str(int(claims.exp.timestamp()))
    nonce = secrets.token_urlsafe(16)
    return f"{exp}.{nonce}.{_csrf_signature(claims.jti, exp, nonce)}"


def verify_csrf_token(token: str, claims: TokenClaims) -> bool:
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp, nonce, signature = parts
    if not exp.isascii() or not exp.isdigit() or int(exp) <= time.time():
        return False
    expected = _csrf_signature(claims.jti, exp, nonce)
    return hmac.compare_digest(signature.encode(), expected.encode())
