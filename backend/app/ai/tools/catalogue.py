"""Read-only catalogue tools for the Search Agent.

These are the only way the agent learns about products. They reuse the public catalogue
query (`product_repository.search_public`) and the public visibility rule
(`product_service.get_public`), so an agent can never see a draft, archived or
inactive-category product, and every price, stock figure and auction state shown to a
buyer is read from the database at that moment. No tool here writes anything.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schemas.agents import ProductCard, SearchPlan
from app.core.errors import NotFoundError
from app.models import AuctionStatus, ListingType, Product
from app.repositories import auction_repository, product_repository
from app.schemas.product import ProductListItem, ProductQuery
from app.services import auction_service, category_service, product_service

MAX_KEYWORDS = 3
EXCERPT_CHARS = 400


async def category_choices(session: AsyncSession) -> list[tuple[str, str]]:
    """(slug, name) of every active category: the only categories the agent may name."""
    return [(c.slug, c.name) for c in await category_service.list_public(session)]


async def to_card(
    session: AsyncSession, product: Product, *, detail: bool = False
) -> ProductCard:
    base = ProductListItem.model_validate(product)
    price = base.price if base.price is not None else base.starting_price
    auction_status: str | None = None
    bid_count: int | None = None
    if product.listing_type is ListingType.AUCTION:
        auction = await auction_repository.get_by_product(session, product.id)
        now = datetime.now(UTC)
        if auction is not None:
            price = auction.current_price
            bid_count = auction.bid_count
            auction_status = auction_service.lifecycle_status(
                auction, product, now
            ).value
        elif product.auction_end_at and now >= product.auction_end_at:
            auction_status = AuctionStatus.ENDED.value
        else:
            auction_status = AuctionStatus.SCHEDULED.value
    return ProductCard(
        id=product.id,
        title=product.title,
        category=base.category.name,
        category_slug=base.category.slug,
        listing_type=product.listing_type.value,
        price=f"{Decimal(price or 0):.2f}",
        currency=product.currency,
        stock=product.stock,
        auction_status=auction_status,
        bid_count=bid_count,
        auction_end_at=product.auction_end_at,
        primary_image_url=base.primary_image_url,
        specifications=dict(product.specifications)
        if detail and product.specifications
        else None,
        description_excerpt=product.description[:EXCERPT_CHARS] if detail else None,
    )


async def search_catalogue(
    session: AsyncSession, plan: SearchPlan, valid_categories: set[str], limit: int
) -> list[ProductCard]:
    """Active products matching the plan, best keyword coverage first.

    The public search matches one text fragment, so each keyword is searched on its own
    and results are merged: a product matching more keywords ranks higher.
    """
    category = plan.category_slug if plan.category_slug in valid_categories else None
    sort_by = plan.sort_by or "newest"
    keywords = [k.strip() for k in plan.keywords if k.strip()][:MAX_KEYWORDS]
    hits: dict[uuid.UUID, tuple[int, int, Product]] = {}
    for position, keyword in enumerate(keywords or [None]):
        query = ProductQuery(
            search=keyword[:100] if keyword else None,
            category=category,
            listing_type=plan.listing_type,
            min_price=_money(plan.min_price),
            max_price=_money(plan.max_price),
            sort_by=sort_by,
            page_size=limit,
        )
        found, _ = await product_repository.search_public(session, query)
        for rank, product in enumerate(found):
            count, best, _ = hits.get(product.id, (0, rank, product))
            hits[product.id] = (count + 1, min(best, rank + position), product)
    ordered = sorted(hits.values(), key=lambda item: (-item[0], item[1]))
    cards = [await to_card(session, product) for _, _, product in ordered]
    if plan.in_stock_only:
        cards = [c for c in cards if c.stock > 0]
    return cards[:limit]


async def products_for_comparison(
    session: AsyncSession, product_ids: list[uuid.UUID]
) -> list[ProductCard]:
    """Full public detail (specifications included); unavailable products are skipped."""
    cards: list[ProductCard] = []
    for product_id in dict.fromkeys(product_ids):
        try:
            product = await product_service.get_public(session, product_id)
        except NotFoundError:
            continue
        cards.append(await to_card(session, product, detail=True))
    return cards


def _money(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 2)))
