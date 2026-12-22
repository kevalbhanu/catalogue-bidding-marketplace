import uuid
from datetime import UTC, datetime
from decimal import Decimal
from math import ceil
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.core.slug import slugify
from app.models import ListingType, Product, ProductStatus, RoleName, User
from app.repositories import category_repository as categories
from app.repositories import product_repository as products
from app.schemas.product import (
    Page,
    ProductCreate,
    ProductListItem,
    ProductManageListItem,
    ProductQuery,
    ProductUpdate,
    SellerProductQuery,
)
from app.services import auction_service

# Allowed status changes. Publishing (-> ACTIVE) is additionally validated.
TRANSITIONS: dict[ProductStatus, set[ProductStatus]] = {
    ProductStatus.DRAFT: {ProductStatus.ACTIVE, ProductStatus.ARCHIVED},
    ProductStatus.ACTIVE: {ProductStatus.DRAFT, ProductStatus.ARCHIVED},
    ProductStatus.ARCHIVED: {ProductStatus.DRAFT},
}

_LISTING_FIELDS = (
    "listing_type",
    "price",
    "starting_price",
    "reserve_price",
    "buy_now_price",
    "auction_start_at",
    "auction_end_at",
)


def validate_listing(
    *,
    listing_type: ListingType,
    price: Decimal | None,
    starting_price: Decimal | None,
    reserve_price: Decimal | None,
    buy_now_price: Decimal | None,
    auction_start_at: datetime | None,
    auction_end_at: datetime | None,
) -> None:
    """Listing-type-specific pricing rules (mirrored by CHECK constraints in the DB)."""
    if listing_type is ListingType.FIXED_PRICE:
        if price is None:
            raise DomainValidationError("Fixed-price listings require a price")
        extras = {
            "starting_price": starting_price,
            "reserve_price": reserve_price,
            "buy_now_price": buy_now_price,
            "auction_start_at": auction_start_at,
            "auction_end_at": auction_end_at,
        }
        used = [name for name, value in extras.items() if value is not None]
        if used:
            raise DomainValidationError(
                f"Fixed-price listings must not set: {', '.join(used)}"
            )
        return
    if starting_price is None:
        raise DomainValidationError("Auction listings require a starting_price")
    if price is not None:
        raise DomainValidationError("Auction listings must not set price")
    if auction_start_at is None or auction_end_at is None:
        raise DomainValidationError(
            "Auction listings require auction_start_at and auction_end_at"
        )
    if auction_end_at <= auction_start_at:
        raise DomainValidationError("auction_end_at must be after auction_start_at")
    if reserve_price is not None and reserve_price < starting_price:
        raise DomainValidationError("reserve_price must not be below starting_price")
    if buy_now_price is not None and buy_now_price <= starting_price:
        raise DomainValidationError("buy_now_price must be above starting_price")


def _validate_product(product: Product) -> None:
    validate_listing(
        listing_type=product.listing_type,
        price=product.price,
        starting_price=product.starting_price,
        reserve_price=product.reserve_price,
        buy_now_price=product.buy_now_price,
        auction_start_at=product.auction_start_at,
        auction_end_at=product.auction_end_at,
    )


def _validate_publishable(product: Product, *, require_stock: bool = True) -> None:
    _validate_product(product)
    if not product.category.is_active:
        raise DomainValidationError("Cannot publish into an inactive category")
    if require_stock and product.stock < 1:
        raise DomainValidationError("Cannot publish a product without stock")
    if (
        product.listing_type is ListingType.AUCTION
        and product.auction_end_at is not None
        and product.auction_end_at <= datetime.now(UTC)
    ):
        raise DomainValidationError("Cannot publish an auction that has already ended")


def _is_admin(user: User) -> bool:
    return any(role.name == RoleName.ADMIN for role in user.roles)


def authorize_owner(user: User, product: Product | None) -> Product:
    """Owner or admin only. Others get 404 so draft products are not discoverable."""
    if product is None or not (_is_admin(user) or product.seller_id == user.id):
        raise NotFoundError("Product not found")
    return product


def _total_pages(total: int, page_size: int) -> int:
    return ceil(total / page_size) if total else 0


async def _unique_slug(session: AsyncSession, title: str) -> str:
    base = slugify(title)[:200] or "product"
    for _ in range(5):
        slug = f"{base}-{uuid.uuid4().hex[:8]}"
        if not await products.slug_exists(session, slug):
            return slug
    raise ConflictError("Could not allocate a unique slug, please retry")


async def _active_category(session: AsyncSession, category_id: uuid.UUID) -> None:
    category = await categories.get_by_id(session, category_id)
    if category is None:
        raise DomainValidationError("Category does not exist")
    if not category.is_active:
        raise DomainValidationError("Category is not active")


async def create_product(
    session: AsyncSession, seller: User, data: ProductCreate
) -> Product:
    await _active_category(session, data.category_id)
    product = Product(
        seller_id=seller.id,  # always the authenticated user, never client input
        category_id=data.category_id,
        title=data.title,
        slug=await _unique_slug(session, data.title),
        description=data.description,
        specifications=data.specifications,
        listing_type=data.listing_type,
        status=ProductStatus.DRAFT,
        price=data.price,
        starting_price=data.starting_price,
        reserve_price=data.reserve_price,
        buy_now_price=data.buy_now_price,
        stock=data.stock,
        auction_start_at=data.auction_start_at,
        auction_end_at=data.auction_end_at,
    )
    _validate_product(product)
    await products.add(session, product)
    await auction_service.sync_with_product(session, product)
    await session.commit()
    return await _reload(session, product.id)


async def _reload(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await products.get(session, product_id)
    assert product is not None
    return product


async def get_public(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await products.get(session, product_id)
    if (
        product is None
        or product.status is not ProductStatus.ACTIVE
        or not product.category.is_active
    ):
        raise NotFoundError("Product not found")
    return product


async def search_public(
    session: AsyncSession, query: ProductQuery
) -> Page[ProductListItem]:
    items, total = await products.search_public(session, query)
    return Page[ProductListItem](
        items=[ProductListItem.model_validate(item) for item in items],
        total=total,
        page=query.page,
        page_size=query.page_size,
        total_pages=_total_pages(total, query.page_size),
    )


async def list_for_seller(
    session: AsyncSession, seller: User, query: SellerProductQuery
) -> Page[ProductManageListItem]:
    items, total = await products.list_by_seller(
        session, seller.id, query.status, query.page, query.page_size
    )
    return Page[ProductManageListItem](
        items=[ProductManageListItem.model_validate(item) for item in items],
        total=total,
        page=query.page,
        page_size=query.page_size,
        total_pages=_total_pages(total, query.page_size),
    )


async def get_managed(
    session: AsyncSession, user: User, product_id: uuid.UUID
) -> Product:
    return authorize_owner(user, await products.get(session, product_id))


async def update_product(
    session: AsyncSession, user: User, product_id: uuid.UUID, data: ProductUpdate
) -> Product:
    product = authorize_owner(
        user, await products.get(session, product_id, for_update=True)
    )
    changes: dict[str, Any] = data.model_dump(exclude_unset=True)
    expected_stock = changes.pop("expected_stock", None)
    if "stock" in changes and product.stock != expected_stock:
        # Checked under the product row lock that checkout also takes.
        raise ConflictError(
            f"Stock changed to {product.stock} since you loaded this product. "
            "Reload it and try again."
        )
    new_status = changes.pop("status", None)
    await auction_service.guard_listing_edit(session, product, changes, new_status)

    if "category_id" in changes and changes["category_id"] != product.category_id:
        await _active_category(session, changes["category_id"])
    for field, value in changes.items():
        setattr(product, field, value)
    if any(field in changes for field in _LISTING_FIELDS):
        _validate_product(product)

    if new_status is not None and new_status is not product.status:
        if new_status not in TRANSITIONS[product.status]:
            raise DomainValidationError(
                f"Cannot change status from {product.status} to {new_status}"
            )
        if new_status is ProductStatus.ACTIVE:
            if "category_id" in changes:  # relationship still holds the old category
                await session.flush()
                product = await _reload(session, product.id)
            _validate_publishable(product)
        product.status = new_status
    elif product.status is ProductStatus.ACTIVE:
        # Edits to an already-published product must keep it publishable.
        if "category_id" in changes:
            await session.flush()
            product = await _reload(session, product.id)
        # A sold-out listing (stock sold to buyers) stays editable; stock is only
        # required when the seller touches it.
        _validate_publishable(product, require_stock="stock" in changes)

    try:
        await session.flush()
        await auction_service.sync_with_product(session, product)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise DomainValidationError(
            "Product data violates a database constraint"
        ) from None
    return await _reload(session, product.id)


async def archive_product(
    session: AsyncSession, user: User, product_id: uuid.UUID
) -> Product:
    """DELETE semantics: soft-delete by archiving. Idempotent."""
    product = authorize_owner(
        user, await products.get(session, product_id, for_update=True)
    )
    if product.status is not ProductStatus.ARCHIVED:
        product.status = ProductStatus.ARCHIVED
        await session.commit()
        product = await _reload(session, product.id)
    return product
