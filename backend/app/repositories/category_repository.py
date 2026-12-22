import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category, Product

# Repository methods never commit; the service layer owns the transaction.


async def list_categories(
    session: AsyncSession, *, only_active: bool
) -> list[Category]:
    statement = select(Category).order_by(Category.name, Category.id)
    if only_active:
        statement = statement.where(Category.is_active)
    return list(await session.scalars(statement))


async def get_by_id(session: AsyncSession, category_id: uuid.UUID) -> Category | None:
    return await session.get(Category, category_id)


async def get_by_slug(session: AsyncSession, slug: str) -> Category | None:
    return await session.scalar(select(Category).where(Category.slug == slug))


async def get_by_name_ci(session: AsyncSession, name: str) -> Category | None:
    return await session.scalar(
        select(Category).where(func.lower(Category.name) == name.lower())
    )


async def add(session: AsyncSession, category: Category) -> Category:
    session.add(category)
    await session.flush()  # surfaces unique violations immediately
    return category


async def delete(session: AsyncSession, category: Category) -> None:
    await session.delete(category)
    await session.flush()


async def count_products(session: AsyncSession, category_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            select(func.count(Product.id)).where(Product.category_id == category_id)
        )
        or 0
    )
