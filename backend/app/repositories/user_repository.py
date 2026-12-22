import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Role, User, user_roles

# Repository methods never commit; the service layer owns the transaction.


async def get_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def get_by_id(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def create_user(
    session: AsyncSession, *, email: str, full_name: str, hashed_password: str
) -> User:
    user = User(
        email=email, full_name=full_name, hashed_password=hashed_password, roles=[]
    )
    session.add(user)
    await session.flush()  # surfaces the unique-email violation immediately
    return user


async def get_user_roles(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    result = await session.scalars(
        select(Role.name)
        .join(user_roles, user_roles.c.role_id == Role.id)
        .where(user_roles.c.user_id == user_id)
        .order_by(Role.name)
    )
    return list(result)


async def _get_role_id(session: AsyncSession, role_name: str) -> uuid.UUID:
    role_id = await session.scalar(select(Role.id).where(Role.name == role_name))
    if role_id is None:
        raise LookupError(f"Role {role_name} is not seeded")
    return role_id


async def assign_role(
    session: AsyncSession, user_id: uuid.UUID, role_name: str
) -> None:
    role_id = await _get_role_id(session, role_name)
    statement = insert(user_roles).values(user_id=user_id, role_id=role_id)
    await session.execute(statement.on_conflict_do_nothing())


async def remove_role(
    session: AsyncSession, user_id: uuid.UUID, role_name: str
) -> None:
    role_id = await _get_role_id(session, role_name)
    await session.execute(
        delete(user_roles).where(
            user_roles.c.user_id == user_id, user_roles.c.role_id == role_id
        )
    )


async def increment_token_version(session: AsyncSession, user_id: uuid.UUID) -> None:
    # Atomic in SQL so concurrent logouts cannot lose an increment.
    await session.execute(
        update(User)
        .where(User.id == user_id)
        .values(token_version=User.token_version + 1)
    )
