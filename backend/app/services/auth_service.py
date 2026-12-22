import asyncio

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    verify_password,
)
from app.models import RoleName, User
from app.repositories import user_repository as users
from app.schemas.auth import UserLogin, UserRegister, normalize_email


class EmailAlreadyRegisteredError(Exception):
    pass


class InvalidCredentialsError(Exception):
    pass


async def register_user(session: AsyncSession, data: UserRegister) -> User:
    email = normalize_email(data.email)
    if await users.get_by_email(session, email) is not None:
        raise EmailAlreadyRegisteredError
    # Argon2 is CPU-bound; keep it off the event loop.
    hashed_password = await asyncio.to_thread(hash_password, data.password)
    try:
        user = await users.create_user(
            session,
            email=email,
            full_name=data.full_name,
            hashed_password=hashed_password,
        )
    except IntegrityError:  # concurrent registration won the race
        await session.rollback()
        raise EmailAlreadyRegisteredError from None
    # The only role a registration can ever receive; assigned by trusted code.
    await users.assign_role(session, user.id, RoleName.BUYER)
    await session.commit()
    await session.refresh(user, attribute_names=["roles"])
    return user


async def authenticate(session: AsyncSession, data: UserLogin) -> tuple[User, str]:
    user = await users.get_by_email(session, normalize_email(data.email))
    stored_hash = user.hashed_password if user else DUMMY_PASSWORD_HASH
    password_ok = await asyncio.to_thread(verify_password, data.password, stored_hash)
    if user is None or not password_ok or not user.is_active:
        raise InvalidCredentialsError
    return user, create_access_token(user.id, user.token_version)


async def logout_user(session: AsyncSession, user: User) -> None:
    """Invalidate every access token issued to this user."""
    await users.increment_token_version(session, user.id)
    await session.commit()
