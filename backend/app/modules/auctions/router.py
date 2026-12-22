import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sse_starlette import EventSourceResponse

from app.core.config import Settings, get_settings
from app.core.dependencies import BuyerUser, CsrfProtected, DbSession
from app.schemas.auction import AuctionInfo, BidAccepted, BidCreate, BidOut
from app.schemas.product import Page
from app.services import auction_service
from app.services.auction_events import broadcaster

router = APIRouter(prefix="/api", tags=["auctions"])
SettingsDep = Annotated[Settings, Depends(get_settings)]

HEARTBEAT_SECONDS = 15


@router.get("/products/{product_id}/auction", response_model=AuctionInfo)
async def get_auction(
    product_id: uuid.UUID, db: DbSession, settings: SettingsDep
) -> AuctionInfo:
    return await auction_service.get_info(db, settings, product_id)


@router.get("/products/{product_id}/bids", response_model=Page[BidOut])
async def list_bids(
    product_id: uuid.UUID,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
) -> Page[BidOut]:
    return await auction_service.list_bids(db, product_id, page, page_size)


@router.post(
    "/products/{product_id}/bids",
    response_model=BidAccepted,
    status_code=status.HTTP_201_CREATED,
)
async def place_bid(
    product_id: uuid.UUID,
    data: BidCreate,
    bidder: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
) -> BidAccepted:
    # The bidder is always the authenticated user; the body carries only the amount.
    return await auction_service.place_bid(
        db, settings, bidder, product_id, data.amount
    )


async def event_stream(product_id: uuid.UUID) -> AsyncIterator[dict[str, str]]:
    """Yields committed auction events for one product until the client leaves."""
    # Runs right after sse-starlette sends the headers, before any later request can be
    # served, so the browser's onopen refetch always reads state after this subscription.
    subscription = broadcaster.subscribe(product_id)
    try:
        while (event := await subscription.queue.get()) is not None:
            yield {
                "event": event.type,
                "id": event.id,
                "data": json.dumps(event.payload()),
            }
    finally:
        broadcaster.unsubscribe(subscription)


@router.get("/products/{product_id}/auction/events")
async def auction_events(product_id: uuid.UUID, db: DbSession) -> EventSourceResponse:
    await auction_service.require_public_auction(db, product_id)
    # Release the connection now: the stream may stay open for hours.
    await db.close()
    return EventSourceResponse(
        event_stream(product_id),
        ping=HEARTBEAT_SECONDS,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
