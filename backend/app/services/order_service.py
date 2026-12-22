"""Orders: cart checkout, Buy Now, auction-winner purchase, cancellation.

Stock policy: stock is deducted when the order is created (PENDING_PAYMENT) and given
back exactly once if the order is cancelled or its payment fails. The transition
PENDING_PAYMENT -> CANCELLED happens under the order's row lock, which is what makes
"exactly once" true.

Every product row touched by an order is locked first, in id order, so concurrent
checkouts serialise per product and cannot oversell or deadlock.
"""

import base64
import secrets
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, DomainError, ForbiddenError, NotFoundError
from app.models import (
    Auction,
    AuctionStatus,
    ListingType,
    Order,
    OrderItem,
    OrderStatus,
    PaymentStatus,
    Product,
    ProductStatus,
    User,
)
from app.repositories import auction_repository as auctions
from app.repositories import order_repository as repo
from app.repositories import product_repository as products
from app.schemas.order import AuctionPurchaseStatus, BuyNowRequest, OrderOut
from app.schemas.product import Page
from app.services.cart_service import purchase_problem

ZERO = Decimal("0.00")
KEY_IN_USE = "This Idempotency-Key was already used for a different request"


@dataclass(frozen=True)
class Line:
    product: Product
    quantity: int
    unit_price: Decimal


def _order_number() -> str:
    # 64 random bits: unique in practice and not guessable from a neighbouring order.
    return "ORD-" + base64.b32encode(secrets.token_bytes(8)).decode().rstrip("=")


def single_currency(currencies: set[str]) -> str:
    """Amounts of different currencies are never added together."""
    if len(currencies) != 1:
        raise ConflictError("All items in an order must use the same currency")
    return next(iter(currencies))


def _to_out(order: Order) -> OrderOut:
    return OrderOut.model_validate(order)


async def _create_order(
    session: AsyncSession,
    buyer: User,
    lines: list[Line],
    *,
    auction: Auction | None = None,
    idempotency_key: str | None = None,
) -> Order:
    """Build the order from authoritative lines and deduct stock. Products are locked."""
    currency = single_currency({line.product.currency for line in lines})
    subtotal = sum((line.unit_price * line.quantity for line in lines), ZERO)
    order = Order(
        buyer_id=buyer.id,
        order_number=_order_number(),
        status=OrderStatus.PENDING_PAYMENT,
        payment_status=PaymentStatus.PENDING,
        subtotal=subtotal,
        total_amount=subtotal,
        currency=currency,
        auction_id=auction.id if auction else None,
        idempotency_key=idempotency_key,
        items=[
            OrderItem(
                product_id=line.product.id,
                seller_id=line.product.seller_id,
                product_title_snapshot=line.product.title,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.unit_price * line.quantity,
                currency=line.product.currency,
            )
            for line in lines
        ],
    )
    for line in lines:
        line.product.stock -= line.quantity  # CHECK stock >= 0 is the last backstop
    try:
        return await repo.add_order(session, order)
    except IntegrityError as error:
        # Two requests with one key but different products do not share a product lock,
        # so the unique index is what stops the second.
        if idempotency_key and "uq_orders_buyer_idempotency_key" in str(error.orig):
            await session.rollback()
            raise ConflictError(KEY_IN_USE) from None
        raise


def _fixed_line(product: Product, quantity: int, buyer: User) -> Line:
    problem = purchase_problem(product, quantity, buyer)
    if problem:
        raise ConflictError(f"{product.title}: {problem}")
    assert product.price is not None  # fixed-price shape CHECK
    return Line(product, quantity, product.price)


# ------------------------------------------------------------------- checkout
async def checkout_cart(
    session: AsyncSession, buyer: User, idempotency_key: str | None
) -> OrderOut:
    cart = await repo.lock_cart(session, buyer.id)  # a second submit waits here
    items = await repo.cart_items(session, cart.id)
    if idempotency_key:
        replay = await repo.find_by_idempotency_key(session, buyer.id, idempotency_key)
        if replay:
            if (
                items
            ):  # a retry finds the cart already emptied; a full cart is a new request
                raise ConflictError(KEY_IN_USE)
            return _to_out(replay)
    if not items:
        raise ConflictError("Your cart is empty")
    locked = await repo.lock_products(session, [item.product_id for item in items])
    lines = []
    for item in items:
        product = locked.get(item.product_id)
        if product is None:
            raise ConflictError("A product in your cart no longer exists")
        lines.append(_fixed_line(product, item.quantity, buyer))
    order = await _create_order(session, buyer, lines, idempotency_key=idempotency_key)
    for item in items:  # cleared in the same transaction as the order
        await session.delete(item)
    await session.commit()
    return _to_out(order)


async def buy_now(
    session: AsyncSession,
    buyer: User,
    data: BuyNowRequest,
    idempotency_key: str,
) -> OrderOut:
    locked = await repo.lock_products(session, [data.product_id])
    # After the product lock, so racing retries line up.
    replay = await repo.find_by_idempotency_key(session, buyer.id, idempotency_key)
    if replay:
        same = replay.auction_id is None and [
            (i.product_id, i.quantity) for i in replay.items
        ] == [(data.product_id, data.quantity)]
        if not same:
            raise ConflictError(KEY_IN_USE)
        return _to_out(replay)
    product = locked.get(data.product_id)
    # Same visibility rule as the cart: unpublished products do not exist for buyers.
    if (
        product is None
        or product.status is not ProductStatus.ACTIVE
        or not product.category.is_active
    ):
        raise NotFoundError("Product not found")
    line = _fixed_line(product, data.quantity, buyer)
    order = await _create_order(session, buyer, [line], idempotency_key=idempotency_key)
    await session.commit()
    return _to_out(order)


# ------------------------------------------------------------ auction purchase
def _auction_denial(
    auction: Auction | None, product: Product, buyer: User, live: Order | None
) -> DomainError | None:
    """Why `buyer` cannot purchase this auction now. Order matters: a non-winner is
    refused before anything about the winner's order or stock can be revealed."""
    if auction is None or auction.status is not AuctionStatus.SETTLED:
        return ConflictError("This auction has not been settled yet")
    if auction.winner_user_id is None:
        return ConflictError("This auction ended without a winning bid")
    if auction.winner_user_id != buyer.id:
        return ForbiddenError("Only the winning bidder can purchase this auction")
    if live is not None:
        return ConflictError("An order for this auction already exists")
    if product.stock < 1:
        return ConflictError("This item is no longer available")
    return None


async def auction_purchase_status(
    session: AsyncSession, buyer: User, product_id: uuid.UUID
) -> AuctionPurchaseStatus:
    product = await products.get(session, product_id)
    if product is None or product.listing_type is not ListingType.AUCTION:
        raise NotFoundError("Auction not found")
    auction = await auctions.get_by_product(session, product_id)
    live = await repo.live_order_for_auction(session, auction.id) if auction else None
    denial = _auction_denial(auction, product, buyer, live)
    if denial is None:
        assert auction is not None
        return AuctionPurchaseStatus(
            eligible=True,
            reason=None,
            amount=auction.winning_bid_amount,
            currency=product.currency,
            order_id=None,
        )
    mine = auction is not None and auction.winner_user_id == buyer.id
    # Only the winner learns the amount (or their order); others just get the reason.
    return AuctionPurchaseStatus(
        eligible=False,
        reason=denial.detail,
        amount=auction.winning_bid_amount if mine and auction else None,
        currency=product.currency if mine else None,
        order_id=live.id if live and mine else None,
    )


async def checkout_auction(
    session: AsyncSession, buyer: User, product_id: uuid.UUID
) -> OrderOut:
    # Product first, then auction: the same lock order as bidding and settlement.
    locked = await repo.lock_products(session, [product_id])
    product = locked.get(product_id)
    if product is None or product.listing_type is not ListingType.AUCTION:
        raise NotFoundError("Auction not found")
    auction = await auctions.lock_auction(session, product_id)
    live = await repo.live_order_for_auction(session, auction.id) if auction else None
    denial = _auction_denial(auction, product, buyer, live)
    if denial is not None:
        raise denial
    assert auction is not None and auction.winning_bid_amount is not None
    order = await _create_order(
        session,
        buyer,
        [Line(product, 1, auction.winning_bid_amount)],  # the winning bid, not a price
        auction=auction,
    )
    await session.commit()
    return _to_out(order)


# --------------------------------------------------------------------- reading
async def list_orders(
    session: AsyncSession, buyer: User, page: int, page_size: int
) -> Page[OrderOut]:
    orders, total = await repo.list_orders(session, buyer.id, page, page_size)
    return Page[OrderOut](
        items=[_to_out(order) for order in orders],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=-(-total // page_size),
    )


async def get_order(
    session: AsyncSession, buyer: User, order_id: uuid.UUID
) -> OrderOut:
    order = await repo.get_order(session, order_id, buyer.id)
    if order is None:  # not found and not yours look identical
        raise NotFoundError("Order not found")
    return _to_out(order)


# ---------------------------------------------------------------- cancellation
async def release_stock(session: AsyncSession, order: Order) -> None:
    """Give an order's stock back. Call only on the PENDING_PAYMENT -> CANCELLED edge."""
    ids = [item.product_id for item in order.items if item.product_id]
    locked = await repo.lock_products(session, ids)
    for item in order.items:
        product = locked.get(item.product_id) if item.product_id else None
        if product is not None:
            product.stock += item.quantity


async def cancel_order(
    session: AsyncSession, buyer: User, order_id: uuid.UUID
) -> OrderOut:
    order = await repo.lock_order(session, order_id, buyer.id)
    if order is None:
        raise NotFoundError("Order not found")
    if order.status is OrderStatus.CANCELLED:  # idempotent: nothing more to do
        return _to_out(order)
    if order.status is not OrderStatus.PENDING_PAYMENT:
        raise ConflictError("A paid order cannot be cancelled")
    order.status = OrderStatus.CANCELLED  # payment stays PENDING: nothing was charged
    await release_stock(session, order)
    await session.commit()
    return _to_out(order)
