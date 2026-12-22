import uuid
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.models import CartItem, ListingType, Product, ProductStatus, User
from app.repositories import order_repository as repo
from app.repositories import product_repository as products
from app.schemas.order import CartItemAdd, CartItemOut, CartItemUpdate, CartOut

ZERO = Decimal("0.00")


def purchase_problem(product: Product, quantity: int, buyer: User) -> str | None:
    """Why `buyer` cannot buy `quantity` of this fixed-price product now (or None).

    The single rule set shared by the cart, Buy Now and checkout. `product` must be
    loaded with its category.
    """
    if product.status is not ProductStatus.ACTIVE or not product.category.is_active:
        return "This product is no longer available"
    if product.listing_type is not ListingType.FIXED_PRICE:
        return "Auction listings cannot be bought this way"
    if product.seller_id == buyer.id:
        return "You cannot buy your own listing"
    if product.stock < 1:
        return "Out of stock"
    if quantity > product.stock:
        return f"Only {product.stock} in stock"
    return None


def _line(item: CartItem, buyer: User) -> CartItemOut:
    product = item.product
    issue = purchase_problem(product, item.quantity, buyer)
    price = product.price if product.listing_type is ListingType.FIXED_PRICE else None
    return CartItemOut(
        id=item.id,
        product_id=product.id,
        title=product.title,
        image_url=product.primary_image_url,
        currency=product.currency,
        unit_price=price,
        quantity=item.quantity,
        line_total=price * item.quantity if price is not None else None,
        available_stock=product.stock,
        available=issue is None,
        issue=issue,
    )


async def get_cart(session: AsyncSession, buyer: User) -> CartOut:
    cart = await repo.get_cart(session, buyer.id)
    items = await repo.cart_items(session, cart.id) if cart else []
    lines = [_line(item, buyer) for item in items]
    payable = [line for line in lines if line.available and line.line_total]
    subtotal = sum((line.line_total for line in payable if line.line_total), ZERO)
    return CartOut(
        items=lines,
        item_count=sum(line.quantity for line in lines),
        subtotal=subtotal,
        total=subtotal,
        currency=lines[0].currency if lines else "INR",
        can_checkout=bool(lines) and len(payable) == len(lines),
    )


async def _visible_product(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await products.get(session, product_id)
    if (
        product is None
        or product.status is not ProductStatus.ACTIVE
        or not product.category.is_active
    ):
        raise NotFoundError("Product not found")
    return product


async def add_item(session: AsyncSession, buyer: User, data: CartItemAdd) -> CartOut:
    cart = await repo.lock_cart(session, buyer.id)  # serialises with checkout
    product = await _visible_product(session, data.product_id)
    existing = await repo.cart_item_for_product(session, cart.id, product.id)
    quantity = data.quantity + (existing.quantity if existing else 0)
    problem = purchase_problem(product, quantity, buyer)
    if problem:
        raise ConflictError(problem)
    if existing:
        existing.quantity = quantity
    else:
        session.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
    await session.commit()
    return await get_cart(session, buyer)


async def update_item(
    session: AsyncSession, buyer: User, item_id: uuid.UUID, data: CartItemUpdate
) -> CartOut:
    cart = await repo.lock_cart(session, buyer.id)
    item = await repo.cart_item(session, cart.id, item_id)
    if item is None:
        raise NotFoundError("Cart item not found")
    product = await _visible_product(session, item.product_id)
    problem = purchase_problem(product, data.quantity, buyer)
    if problem:
        raise ConflictError(problem)
    item.quantity = data.quantity
    await session.commit()
    return await get_cart(session, buyer)


async def remove_item(
    session: AsyncSession, buyer: User, item_id: uuid.UUID
) -> CartOut:
    cart = await repo.lock_cart(session, buyer.id)
    item = await repo.cart_item(session, cart.id, item_id)
    if item is None:
        raise NotFoundError("Cart item not found")
    await session.delete(item)
    await session.commit()
    return await get_cart(session, buyer)


async def clear_cart(session: AsyncSession, buyer: User) -> CartOut:
    cart = await repo.lock_cart(session, buyer.id)
    for item in await repo.cart_items(session, cart.id):
        await session.delete(item)
    await session.commit()
    return await get_cart(session, buyer)
