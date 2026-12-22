import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models import AuctionStatus
from app.schemas.product import Money

SettlementOutcome = str  # NOT_SETTLED | SOLD | NO_BIDS | RESERVE_NOT_MET


class BidCreate(BaseModel):
    """Only the amount is accepted: bidder, auction and prices come from the server."""

    model_config = ConfigDict(extra="forbid")

    amount: Money = Field(gt=0)


class BidOut(BaseModel):
    id: uuid.UUID
    amount: Decimal
    bidder_name: str  # masked ("Aarav S."); never an email
    created_at: datetime


class BidAccepted(BaseModel):
    bid_id: uuid.UUID
    product_id: uuid.UUID
    auction_id: uuid.UUID
    amount: Decimal
    bidder_name: str
    created_at: datetime
    current_price: Decimal
    currency: str
    bid_count: int
    auction_end_at: datetime
    status: AuctionStatus
    extended: bool


class Winner(BaseModel):
    name: str
    amount: Decimal


class AuctionInfo(BaseModel):
    product_id: uuid.UUID
    auction_id: uuid.UUID
    status: AuctionStatus
    currency: str
    starting_price: Decimal
    current_price: Decimal
    minimum_next_bid: Decimal
    has_reserve_price: bool  # the amount itself is never exposed
    buy_now_price: Decimal | None
    auction_start_at: datetime
    auction_end_at: datetime
    bid_count: int
    outcome: str  # NOT_SETTLED | SOLD | NO_BIDS | RESERVE_NOT_MET
    winner: Winner | None
    settled_at: datetime | None
