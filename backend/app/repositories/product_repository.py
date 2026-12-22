import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.models import Category, ListingType, Product, ProductStatus
from app.schemas.product import ProductQuery

# Repository methods never commit; the service layer owns the transaction.

# Loads everything the response schemas read. The seller's roles load via User's own
# selectin default: overriding it would reset the roles of the *current user* too when
# they are the seller (same identity-map object).
_LOAD = (
    joinedload(Product.category),
    joinedload(Product.seller),
    selectinload(Product.images),
)

# Price used for filtering and sorting: fixed price, or the auction's starting price.
EFFECTIVE_PRICE = func.coalesce(Product.price, Product.starting_price)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def get(
    session: AsyncSession, product_id: uuid.UUID, *, for_update: bool = False
) -> Product | None:
    statement = (
        select(Product)
        .where(Product.id == product_id)
        .options(*_LOAD)
        .execution_options(populate_existing=True)
    )
    if for_update:
        # Locks the product row only (not the joined category/seller rows).
        statement = statement.with_for_update(of=Product)
    return await session.scalar(statement)


async def add(session: AsyncSession, product: Product) -> Product:
    session.add(product)
    await session.flush()
    return product


async def slug_exists(session: AsyncSession, slug: str) -> bool:
    return bool(await session.scalar(select(Product.id).where(Product.slug == slug)))


def _public_conditions(query: ProductQuery) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        Product.status == ProductStatus.ACTIVE,
        Category.is_active,
    ]
    if query.search:
        pattern = f"%{_escape_like(query.search)}%"
        conditions.append(
            Product.title.ilike(pattern, escape="\\")
            | Product.description.ilike(pattern, escape="\\")
        )
    if query.category:
        conditions.append(Category.slug == query.category)
    if query.listing_type:
        conditions.append(Product.listing_type == query.listing_type)
    if query.min_price is not None:
        conditions.append(EFFECTIVE_PRICE >= query.min_price)
    if query.max_price is not None:
        conditions.append(EFFECTIVE_PRICE <= query.max_price)
    if query.sort_by == "ending_soon":
        conditions += [
            Product.listing_type == ListingType.AUCTION,
            Product.auction_end_at > datetime.now(UTC),
        ]
    return conditions


def _order_by(query: ProductQuery) -> list[Any]:
    sort_by = query.sort_by
    column: Any
    default_desc: bool
    if sort_by in ("newest", "oldest"):
        column, default_desc = Product.created_at, sort_by == "newest"
    elif sort_by == "ending_soon":
        column, default_desc = Product.auction_end_at, False
    else:
        column, default_desc = EFFECTIVE_PRICE, sort_by == "price_high_to_low"
    desc = default_desc if query.sort_order is None else query.sort_order == "desc"
    primary = column.desc() if desc else column.asc()
    # id as the final tie-breaker makes pagination stable.
    return [primary, Product.id.desc() if desc else Product.id.asc()]


async def _page(
    session: AsyncSession,
    statement: Select[Any],
    conditions: Sequence[ColumnElement[bool]],
    order_by: Sequence[Any],
    page: int,
    page_size: int,
) -> tuple[list[Product], int]:
    total = (
        await session.scalar(
            select(func.count(Product.id)).join(Product.category).where(*conditions)
        )
        or 0
    )
    rows = await session.scalars(
        statement.where(*conditions)
        .order_by(*order_by)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows.unique()), total


async def search_public(
    session: AsyncSession, query: ProductQuery
) -> tuple[list[Product], int]:
    statement = select(Product).join(Product.category).options(*_LOAD)
    return await _page(
        session,
        statement,
        _public_conditions(query),
        _order_by(query),
        query.page,
        query.page_size,
    )


async def list_by_seller(
    session: AsyncSession,
    seller_id: uuid.UUID,
    status: ProductStatus | None,
    page: int,
    page_size: int,
) -> tuple[list[Product], int]:
    conditions: list[ColumnElement[bool]] = [Product.seller_id == seller_id]
    if status:
        conditions.append(Product.status == status)
    statement = select(Product).join(Product.category).options(*_LOAD)
    return await _page(
        session,
        statement,
        conditions,
        [Product.created_at.desc(), Product.id.desc()],
        page,
        page_size,
    )
