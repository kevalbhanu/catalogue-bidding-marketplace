from http.cookies import SimpleCookie

from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import hash_password
from app.models import RoleName
from app.repositories import user_repository as users

PASSWORD = "CorrectHorse-9"


async def create_user(
    session_maker: async_sessionmaker[AsyncSession],
    email: str = "user@example.com",
    roles: tuple[RoleName, ...] = (RoleName.BUYER,),
    *,
    is_active: bool = True,
    password: str = PASSWORD,
):
    """Insert a user directly (trusted code path), bypassing the public API."""
    async with session_maker() as session:
        user = await users.create_user(
            session,
            email=email,
            full_name="Test User",
            hashed_password=hash_password(password),
        )
        user.is_active = is_active
        for role in roles:
            await users.assign_role(session, user.id, role)
        await session.commit()
        await session.refresh(user, attribute_names=["roles"])
        return user


async def login(
    client: AsyncClient, email: str = "user@example.com", password: str = PASSWORD
) -> Response:
    return await client.post(
        "/api/auth/login", json={"email": email, "password": password}
    )


def set_cookie_headers(response: Response) -> dict[str, str]:
    """Raw Set-Cookie header per cookie name, for asserting attributes."""
    parsed = {}
    for header in response.headers.get_list("set-cookie"):
        parsed[SimpleCookie(header).keys().__iter__().__next__()] = header
    return parsed
