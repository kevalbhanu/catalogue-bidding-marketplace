import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.models import (
    Cart,
    CartItem,
    MockPayment,
    Order,
    OrderStatus,
    Product,
)

# Repository methods never commit; the service layer owns the transaction.
#
# LOCK ORDER (everywhere): cart/order row, then product rows sorted by id, then (for
# auction purchases only) the auction row. Phase 4 locks product -> auction; no path
# here takes a product lock before a cart or order lock that is waiting on it.

_PRODUCT_LOAD = (joinedload(Product.category), selectinload(Product.images))


# ----------------------------------------------------------------------- carts
async def lock_cart(session: AsyncSession, user_id: uuid.UUID) -> Cart:
    """The buyer's cart (created on first use), row-locked for this transaction."""
    # ON CONFLICT makes the get-or-create safe when two requests race.
    await session.execute(
        pg_insert(Cart)
        .values(id=uuid.uuid4(), user_id=user_id)
        .on_conflict_do_nothing()
    )
    return await session.scalar(
        select(Cart)
        .where(Cart.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )  # type: ignore[return-value]  # exists: inserted above or already present


async def get_cart(session: AsyncSession, user_id: uuid.UUID) -> Cart | None:
    return await session.scalar(select(Cart).where(Cart.user_id == user_id))


async def cart_items(session: AsyncSession, cart_id: uuid.UUID) -> list[CartItem]:
    rows = await session.scalars(
        select(CartItem)
        .where(CartItem.cart_id == cart_id)
        .options(joinedload(CartItem.product).options(*_PRODUCT_LOAD))
        .order_by(CartItem.created_at, CartItem.id)
        .execution_options(populate_existing=True)
    )
    return list(rows.unique())


async def cart_item(
    session: AsyncSession, cart_id: uuid.UUID, item_id: uuid.UUID
) -> CartItem | None:
    return await session.scalar(
        select(CartItem)
        .where(CartItem.cart_id == cart_id, CartItem.id == item_id)
        .execution_options(populate_existing=True)
    )


async def cart_item_for_product(
    session: AsyncSession, cart_id: uuid.UUID, product_id: uuid.UUID
) -> CartItem | None:
    return await session.scalar(
        select(CartItem)
        .where(CartItem.cart_id == cart_id, CartItem.product_id == product_id)
        .execution_options(populate_existing=True)
    )


# -------------------------------------------------------------------- products
async def lock_products(
    session: AsyncSession, product_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Product]:
    """Lock the given product rows in id order (a fixed order prevents deadlocks)."""
    if not product_ids:
        return {}
    rows = await session.scalars(
        select(Product)
        .where(Product.id.in_(set(product_ids)))
        .options(*_PRODUCT_LOAD)
        .order_by(Product.id)
        .with_for_update(of=Product)
        .execution_options(populate_existing=True)
    )
    return {product.id: product for product in rows.unique()}


# ---------------------------------------------------------------------- orders
async def add_order(session: AsyncSession, order: Order) -> Order:
    session.add(order)
    await session.flush()
    return order


async def lock_order(
    session: AsyncSession, order_id: uuid.UUID, buyer_id: uuid.UUID
) -> Order | None:
    """The buyer's own order, row-locked. Another buyer's order is simply absent."""
    return await session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.buyer_id == buyer_id)
        .options(selectinload(Order.items))
        .with_for_update(of=Order)
        .execution_options(populate_existing=True)
    )


async def get_order(
    session: AsyncSession, order_id: uuid.UUID, buyer_id: uuid.UUID
) -> Order | None:
    return await session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.buyer_id == buyer_id)
        .options(selectinload(Order.items))
        .execution_options(populate_existing=True)
    )


async def find_by_idempotency_key(
    session: AsyncSession, buyer_id: uuid.UUID, key: str
) -> Order | None:
    return await session.scalar(
        select(Order)
        .where(Order.buyer_id == buyer_id, Order.idempotency_key == key)
        .options(selectinload(Order.items))
    )


async def live_order_for_auction(
    session: AsyncSession, auction_id: uuid.UUID
) -> Order | None:
    return await session.scalar(
        select(Order)
        .where(Order.auction_id == auction_id, Order.status != OrderStatus.CANCELLED)
        .options(selectinload(Order.items))
    )


async def list_orders(
    session: AsyncSession, buyer_id: uuid.UUID, page: int, page_size: int
) -> tuple[list[Order], int]:
    total = await session.scalar(
        select(func.count(Order.id)).where(Order.buyer_id == buyer_id)
    )
    rows = await session.scalars(
        select(Order)
        .where(Order.buyer_id == buyer_id)
        .options(selectinload(Order.items))
        .order_by(Order.created_at.desc(), Order.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total or 0


async def add_payment(session: AsyncSession, payment: MockPayment) -> MockPayment:
    session.add(payment)
    await session.flush()
    return payment
