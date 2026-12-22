"""Auction lifecycle, bidding and settlement.

All decisions here are deterministic and made by the backend inside PostgreSQL
transactions. Concurrency rule: every operation locks the *product* row first and then
the *auction* row (`SELECT ... FOR UPDATE`), so bids, settlement and seller edits for
one auction are serialised, and a stale read can never be acted on.

Events are published only after `commit()` succeeds.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import ceil
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.models import (
    Auction,
    AuctionStatus,
    Bid,
    ListingType,
    Product,
    ProductStatus,
    User,
)
from app.repositories import auction_repository as repo
from app.schemas.auction import AuctionInfo, BidAccepted, BidOut, Winner
from app.schemas.product import Page
from app.services.auction_events import AuctionEvent, broadcaster

logger = logging.getLogger(__name__)

# Listing fields a seller may no longer change once bidding or settlement has happened.
_LOCKED_FIELDS = (
    "listing_type",
    "starting_price",
    "reserve_price",
    "buy_now_price",
    "auction_start_at",
    "auction_end_at",
)


class BidTooLowError(ConflictError):
    pass


def public_name(full_name: str) -> str:
    """'Aarav Sharma' -> 'Aarav S.'. Bid history is public, so no full names or emails."""
    parts = full_name.split()
    if len(parts) < 2:
        return parts[0] if parts else "Bidder"
    return f"{parts[0]} {parts[-1][0].upper()}."


def lifecycle_status(
    auction: Auction, product: Product, now: datetime
) -> AuctionStatus:
    """Status implied by the clock; only SETTLED is purely a stored fact."""
    if auction.status is AuctionStatus.SETTLED:
        return AuctionStatus.SETTLED
    assert product.auction_start_at is not None and product.auction_end_at is not None
    if now >= product.auction_end_at:
        return AuctionStatus.ENDED
    if now >= product.auction_start_at:
        return AuctionStatus.LIVE
    return AuctionStatus.SCHEDULED


def _snapshot(auction: Auction, product: Product) -> dict[str, Any]:
    assert product.auction_end_at is not None
    return {
        "currency": product.currency,
        "current_price": str(auction.current_price),
        "bid_count": auction.bid_count,
        "auction_end_at": product.auction_end_at.isoformat(),
        "status": auction.status.value,
    }


def _event(
    type_: str, auction: Auction, product: Product, **extra: Any
) -> AuctionEvent:
    return AuctionEvent(
        type=type_,
        product_id=product.id,
        auction_id=auction.id,
        data=_snapshot(auction, product) | extra,
    )


def _publish(events: list[AuctionEvent]) -> None:
    for event in events:
        broadcaster.publish(event)


async def _locked_auction(
    session: AsyncSession, product: Product, now: datetime
) -> Auction:
    """The auction row (locked), created on first use for auction listings that
    pre-date the auctions table or were inserted without one. Product must be locked."""
    auction = await repo.lock_auction(session, product.id)
    if auction is None:
        assert product.starting_price is not None
        auction = await repo.add_auction(
            session,
            Auction(
                product_id=product.id,
                status=_time_status(product, now),
                current_price=product.starting_price,
                bid_count=0,
            ),
        )
    return auction


_RANK = {
    AuctionStatus.SCHEDULED: 0,
    AuctionStatus.LIVE: 1,
    AuctionStatus.ENDED: 2,
    AuctionStatus.SETTLED: 3,
}


def _time_status(product: Product, now: datetime) -> AuctionStatus:
    assert product.auction_start_at is not None and product.auction_end_at is not None
    if now >= product.auction_end_at:
        return AuctionStatus.ENDED
    if now >= product.auction_start_at:
        return AuctionStatus.LIVE
    return AuctionStatus.SCHEDULED


# --------------------------------------------------------------------- reads
def _outcome(auction: Auction, product: Product) -> str:
    if auction.status is not AuctionStatus.SETTLED:
        return "NOT_SETTLED"
    if auction.winner_user_id is not None:
        return "SOLD"
    return "NO_BIDS" if auction.bid_count == 0 else "RESERVE_NOT_MET"


async def get_info(
    session: AsyncSession, settings: Settings, product_id: uuid.UUID
) -> AuctionInfo:
    product = await repo.get_visible_product(session, product_id)
    if product is None:
        raise NotFoundError("Product not found")
    if product.listing_type is not ListingType.AUCTION:
        raise ConflictError("This product is not an auction")
    auction = await repo.get_by_product(session, product_id)
    if auction is None:  # legacy row: create it under the lock, then re-read
        locked = await repo.lock_product(session, product_id)
        assert locked is not None
        await _locked_auction(session, locked, datetime.now(UTC))
        await session.commit()
        auction = await repo.get_by_product(session, product_id)
        assert auction is not None
    now = datetime.now(UTC)
    assert product.starting_price is not None
    assert product.auction_start_at is not None and product.auction_end_at is not None
    winner = None
    if auction.winner_user_id is not None and auction.winning_bid_amount is not None:
        user = await session.get(User, auction.winner_user_id)
        assert user is not None
        winner = Winner(
            name=public_name(user.full_name), amount=auction.winning_bid_amount
        )
    return AuctionInfo(
        product_id=product.id,
        auction_id=auction.id,
        status=lifecycle_status(auction, product, now),
        currency=product.currency,
        starting_price=product.starting_price,
        current_price=auction.current_price,
        minimum_next_bid=auction.current_price + settings.auction_min_bid_increment,
        has_reserve_price=product.reserve_price is not None,
        buy_now_price=product.buy_now_price,
        auction_start_at=product.auction_start_at,
        auction_end_at=product.auction_end_at,
        bid_count=auction.bid_count,
        outcome=_outcome(auction, product),
        winner=winner,
        settled_at=auction.settled_at,
    )


async def list_bids(
    session: AsyncSession, product_id: uuid.UUID, page: int, page_size: int
) -> Page[BidOut]:
    product = await repo.get_visible_product(session, product_id)
    if product is None:
        raise NotFoundError("Product not found")
    if product.listing_type is not ListingType.AUCTION:
        raise ConflictError("This product is not an auction")
    auction = await repo.get_by_product(session, product_id)
    if auction is None:
        return Page[BidOut](
            items=[], total=0, page=page, page_size=page_size, total_pages=0
        )
    bids, total = await repo.list_bids(session, auction.id, page, page_size)
    return Page[BidOut](
        items=[
            BidOut(
                id=bid.id,
                amount=bid.amount,
                bidder_name=public_name(bid.bidder.full_name),
                created_at=bid.created_at,
            )
            for bid in bids
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=ceil(total / page_size) if total else 0,
    )


async def require_public_auction(session: AsyncSession, product_id: uuid.UUID) -> None:
    product = await repo.get_visible_product(session, product_id)
    if product is None:
        raise NotFoundError("Product not found")
    if product.listing_type is not ListingType.AUCTION:
        raise ConflictError("This product is not an auction")


# ------------------------------------------------------------------- bidding
async def place_bid(
    session: AsyncSession,
    settings: Settings,
    bidder: User,
    product_id: uuid.UUID,
    amount: Decimal,
    *,
    now: datetime | None = None,
) -> BidAccepted:
    """Accept or reject one bid atomically. `now` is injectable for boundary tests."""
    amount = amount.quantize(Decimal("0.01"))  # same scale as NUMERIC(12,2)
    product = await repo.lock_product(session, product_id)
    if (
        product is None
        or product.status is not ProductStatus.ACTIVE
        or not await repo.category_is_active(session, product.category_id)
    ):
        raise NotFoundError("Product not found")
    if product.listing_type is not ListingType.AUCTION:
        raise ConflictError("This product is not an auction")
    # Time is read only after the lock is held, so a bid that waited for a competing
    # transaction is judged against the committed (possibly extended) end time.
    now = now or datetime.now(UTC)
    auction = await _locked_auction(session, product, now)
    state = lifecycle_status(auction, product, now)
    if state is AuctionStatus.SCHEDULED:
        raise ConflictError("The auction has not started yet")
    if state is not AuctionStatus.LIVE:
        raise ConflictError("The auction has ended")
    if bidder.id == product.seller_id:
        raise ConflictError("You cannot bid on your own listing")

    minimum = auction.current_price + settings.auction_min_bid_increment
    if amount < minimum:
        raise BidTooLowError(
            f"Bid must be at least {minimum}",
            current_price=str(auction.current_price),
            minimum_bid=str(minimum),
        )

    events: list[AuctionEvent] = []
    if auction.status is not AuctionStatus.LIVE:
        auction.status = AuctionStatus.LIVE  # the clock got there before the worker
        events.append(_event("auction_started", auction, product))
    bid = await repo.add_bid(
        session,
        Bid(auction_id=auction.id, bidder_id=bidder.id, amount=amount, created_at=now),
    )
    auction.current_price = amount
    auction.bid_count += 1

    # Anti-sniping: judged on the authoritative end time, inside this transaction.
    assert product.auction_end_at is not None
    extended = product.auction_end_at - now <= timedelta(
        seconds=settings.auction_anti_snipe_window_seconds
    )
    if extended:
        product.auction_end_at += timedelta(
            seconds=settings.auction_anti_snipe_extension_seconds
        )

    bidder_name = public_name(bidder.full_name)
    events.append(
        _event(
            "bid_placed",
            auction,
            product,
            bid={
                "id": str(bid.id),
                "amount": str(amount),
                "bidder_name": bidder_name,
                "created_at": now.isoformat(),
            },
        )
    )
    if extended:
        events.append(_event("auction_extended", auction, product))
    await session.commit()
    _publish(events)  # only reached when the commit succeeded
    return BidAccepted(
        bid_id=bid.id,
        product_id=product.id,
        auction_id=auction.id,
        amount=amount,
        bidder_name=bidder_name,
        created_at=now,
        current_price=auction.current_price,
        currency=product.currency,
        bid_count=auction.bid_count,
        auction_end_at=product.auction_end_at,
        status=auction.status,
        extended=extended,
    )


# ---------------------------------------------------------------- lifecycle
async def start_if_due(
    session: AsyncSession, product_id: uuid.UUID, *, now: datetime | None = None
) -> bool:
    product = await repo.lock_product(session, product_id)
    auction = await repo.lock_auction(session, product_id) if product else None
    now = now or datetime.now(UTC)
    if (
        product is None
        or auction is None
        or auction.status is not AuctionStatus.SCHEDULED
        or lifecycle_status(auction, product, now) is not AuctionStatus.LIVE
    ):
        await session.rollback()
        return False
    auction.status = AuctionStatus.LIVE
    event = _event("auction_started", auction, product)
    await session.commit()
    _publish([event])
    return True


async def end_if_due(
    session: AsyncSession, product_id: uuid.UUID, *, now: datetime | None = None
) -> bool:
    """SCHEDULED/LIVE -> ENDED once the *latest committed* end time has passed."""
    product = await repo.lock_product(session, product_id)
    auction = await repo.lock_auction(session, product_id) if product else None
    now = now or datetime.now(UTC)
    if (
        product is None
        or auction is None
        or auction.status not in (AuctionStatus.SCHEDULED, AuctionStatus.LIVE)
        or lifecycle_status(auction, product, now) is not AuctionStatus.ENDED
    ):
        await session.rollback()
        return False
    auction.status = AuctionStatus.ENDED
    event = _event("auction_ended", auction, product)
    await session.commit()
    _publish([event])
    return True


async def settle(
    session: AsyncSession, product_id: uuid.UUID, *, now: datetime | None = None
) -> bool:
    """Settle an ended auction exactly once. Returns False when there was nothing to do
    (already settled, not ended yet because it was extended, or no such auction)."""
    product = await repo.lock_product(session, product_id)
    auction = await repo.lock_auction(session, product_id) if product else None
    now = now or datetime.now(UTC)
    # Everything is re-checked under the locks: a candidate list may be stale.
    if (
        product is None
        or auction is None
        or auction.status is AuctionStatus.SETTLED
        or lifecycle_status(auction, product, now) is not AuctionStatus.ENDED
    ):
        await session.rollback()
        return False
    events: list[AuctionEvent] = []
    if auction.status is not AuctionStatus.ENDED:
        auction.status = AuctionStatus.ENDED
        events.append(_event("auction_ended", auction, product))

    top = await repo.highest_bid(session, auction.id)
    reserve = product.reserve_price
    winning = top if top and (reserve is None or top.amount >= reserve) else None
    winner_name = None
    if winning is not None:
        winner = await session.get(
            User, winning.bidder_id
        )  # before mutating: autoflush
        assert winner is not None
        winner_name = public_name(winner.full_name)
        auction.winner_user_id = winning.bidder_id
        auction.winning_bid_amount = winning.amount
    auction.status = AuctionStatus.SETTLED
    auction.settled_at = now
    events.append(
        _event(
            "auction_settled",
            auction,
            product,
            has_winner=winning is not None,
            winning_amount=str(winning.amount) if winning else None,
            winner_name=winner_name,
            settled_at=now.isoformat(),
        )
    )
    await session.commit()
    _publish(events)
    return True


async def advance(
    session: AsyncSession, product_id: uuid.UUID, *, now: datetime | None = None
) -> None:
    """Apply every due lifecycle step for one auction (each in its own transaction)."""
    now = now or datetime.now(UTC)
    await start_if_due(session, product_id, now=now)
    await end_if_due(session, product_id, now=now)
    await settle(session, product_id, now=now)


# ------------------------------------------------ seller edits (product service)
async def guard_listing_edit(
    session: AsyncSession,
    product: Product,
    changes: dict[str, Any],
    new_status: ProductStatus | None,
) -> None:
    """Pricing and schedule are frozen once an auction has bids or is settled."""
    auction = await repo.lock_auction(session, product.id)
    if auction is None or (
        auction.bid_count == 0 and auction.status is not AuctionStatus.SETTLED
    ):
        return
    changed = [
        f for f in _LOCKED_FIELDS if f in changes and changes[f] != getattr(product, f)
    ]
    if changed or new_status is ProductStatus.DRAFT:
        raise ConflictError(
            "This auction already has bids or is settled; its price, schedule and "
            "listing type can no longer be changed"
        )


async def sync_with_product(session: AsyncSession, product: Product) -> None:
    """Keep the auction row consistent with the (locked, validated) product."""
    now = datetime.now(UTC)
    auction = await repo.lock_auction(session, product.id)
    if product.listing_type is not ListingType.AUCTION:
        if auction is not None:
            await repo.delete_auction(session, auction)
        return
    if auction is None:
        await _locked_auction(session, product, now)
        return
    if auction.bid_count == 0 and auction.status is not AuctionStatus.SETTLED:
        assert product.starting_price is not None
        auction.current_price = product.starting_price
        # Only move the stored status *back* (an edited schedule); moving forward is
        # left to the bid path / worker so that auction_started/ended are emitted.
        clock = _time_status(product, now)
        if _RANK[auction.status] > _RANK[clock]:
            auction.status = clock
