from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import demo
from app.models import Category, Product, RoleName
from app.repositories import user_repository as users
from tests.helpers import create_user, insert_product, make_category

TOTAL = len(demo.PRODUCTS) + len(demo.AUCTION_DEMOS)


async def test_seed_is_deterministic_idempotent_and_complete(session_maker) -> None:
    async with session_maker() as session:
        assert await demo.seed_demo_products(session) == TOTAL
        assert await demo.seed_demo_products(session) == 0  # second run adds nothing
        total = await session.scalar(select(func.count(Product.id)))
        categories = await session.scalar(select(func.count(Category.id)))
        distinct_categories = await session.scalar(
            select(func.count(func.distinct(Product.category_id)))
        )
    assert total >= 30 and categories == 5 and distinct_categories >= 4


async def test_reset_removes_only_demo_products(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    real_seller = await create_user(
        session_maker, "real@example.com", (RoleName.SELLER,)
    )
    category = await make_category(session_maker, "Mine")
    await insert_product(session_maker, real_seller.id, category.id, title="Real item")
    async with session_maker() as session:
        await demo.seed_demo_products(session)
        deleted = await demo.reset_demo_products(session)
        remaining = list(await session.scalars(select(Product.title)))
    assert deleted == TOTAL
    assert remaining == ["Real item"]


async def test_demo_seller_account_is_disabled(session_maker) -> None:
    async with session_maker() as session:
        await demo.seed_demo_products(session)
        seller = await users.get_by_email(session, demo.DEMO_SELLER_EMAIL)
    assert seller is not None and seller.is_active is False  # login always fails
