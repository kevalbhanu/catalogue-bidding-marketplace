import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models import (
    Auction,
    AuctionStatus,
    Bid,
    Category,
    Product,
    ProductStatus,
)

# Repository methods never commit; the service layer owns the transaction.
#
# LOCK ORDER (everywhere): product row first, then its auction row. Bidding, settlement
# and seller edits all follow it, so they serialise on the product and cannot deadlock.


async def lock_product(session: AsyncSession, product_id: uuid.UUID) -> Product | None:
    """SELECT ... FOR UPDATE on the product row only (no joins, fresh state)."""
    return await session.scalar(
        select(Product)
        .where(Product.id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def lock_auction(session: AsyncSession, product_id: uuid.UUID) -> Auction | None:
    return await session.scalar(
        select(Auction)
        .where(Auction.product_id == product_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def get_by_product(
    session: AsyncSession, product_id: uuid.UUID
) -> Auction | None:
    return await session.scalar(select(Auction).where(Auction.product_id == product_id))


async def category_is_active(session: AsyncSession, category_id: uuid.UUID) -> bool:
    return bool(
        await session.scalar(
            select(Category.is_active).where(Category.id == category_id)
        )
    )


async def add_auction(session: AsyncSession, auction: Auction) -> Auction:
    session.add(auction)
    await session.flush()
    return auction


async def delete_auction(session: AsyncSession, auction: Auction) -> None:
    await session.delete(auction)
    await session.flush()


async def add_bid(session: AsyncSession, bid: Bid) -> Bid:
    session.add(bid)
    await session.flush()
    return bid


async def highest_bid(session: AsyncSession, auction_id: uuid.UUID) -> Bid | None:
    return await session.scalar(
        select(Bid)
        .where(Bid.auction_id == auction_id)
        .order_by(Bid.amount.desc(), Bid.created_at.asc())
        .limit(1)
    )


async def list_bids(
    session: AsyncSession, auction_id: uuid.UUID, page: int, page_size: int
) -> tuple[list[Bid], int]:
    total = await session.scalar(
        select(func.count(Bid.id)).where(Bid.auction_id == auction_id)
    )
    rows = await session.scalars(
        select(Bid)
        .where(Bid.auction_id == auction_id)
        .options(joinedload(Bid.bidder))
        .order_by(Bid.created_at.desc(), Bid.amount.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total or 0


async def due_product_ids(
    session: AsyncSession, now: datetime, limit: int
) -> list[uuid.UUID]:
    """Unsettled auctions whose start or (current) end time has passed.

    Only a *hint*: every candidate is re-checked under row locks before acting.
    """
    rows = await session.scalars(
        select(Auction.product_id)
        .join(Product, Product.id == Auction.product_id)
        .where(
            Auction.status != AuctionStatus.SETTLED,
            (Product.auction_end_at <= now)
            | (
                (Auction.status == AuctionStatus.SCHEDULED)
                & (Product.auction_start_at <= now)
            ),
        )
        .order_by(Product.auction_end_at)
        .limit(limit)
    )
    return list(rows)


async def get_visible_product(
    session: AsyncSession, product_id: uuid.UUID
) -> Product | None:
    """An ACTIVE product in an active category: the same visibility as the catalogue."""
    return await session.scalar(
        select(Product)
        .join(Category, Category.id == Product.category_id)
        .where(
            Product.id == product_id,
            Product.status == ProductStatus.ACTIVE,
            Category.is_active,
        )
    )
