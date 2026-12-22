import asyncio

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.models import Role, RoleName

ROLE_DESCRIPTIONS: dict[RoleName, str] = {
    RoleName.BUYER: "Can browse the catalogue and place bids",
    RoleName.SELLER: "Can list items for sale",
    RoleName.ADMIN: "Platform administrator",
}


async def seed_roles(session: AsyncSession) -> None:
    """Insert the standard roles; safe to run repeatedly."""
    rows = [{"name": n.value, "description": d} for n, d in ROLE_DESCRIPTIONS.items()]
    await session.execute(
        insert(Role).values(rows).on_conflict_do_nothing(index_elements=["name"])
    )
    await session.commit()


async def _main() -> None:
    async with SessionLocal() as session:
        await seed_roles(session)


if __name__ == "__main__":
    asyncio.run(_main())
