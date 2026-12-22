import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.product import Money, Product, _enum
from app.models.user import User


class AuctionStatus(StrEnum):
    SCHEDULED = "SCHEDULED"
    LIVE = "LIVE"
    ENDED = "ENDED"
    SETTLED = "SETTLED"


class Auction(TimestampMixin, Base):
    """Lifecycle and running state of one auction listing.

    Start and end times are NOT stored here: `products.auction_start_at/auction_end_at`
    stay the single source of truth (anti-sniping extends the product's end time).
    """

    __tablename__ = "auctions"
    __table_args__ = (
        CheckConstraint("bid_count >= 0", name="bid_count_non_negative"),
        CheckConstraint("current_price >= 0", name="current_price_non_negative"),
        CheckConstraint(
            "(winner_user_id IS NULL) = (winning_bid_amount IS NULL)",
            name="winner_and_amount_together",
        ),
        CheckConstraint(
            "status <> 'SETTLED' OR settled_at IS NOT NULL",
            name="settled_requires_timestamp",
        ),
        CheckConstraint(
            "status = 'SETTLED' OR (settled_at IS NULL AND winner_user_id IS NULL)",
            name="result_only_when_settled",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # One auction per product; deleting a product (demo reset only) removes it.
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[AuctionStatus] = mapped_column(
        _enum(AuctionStatus, "status"),
        default=AuctionStatus.SCHEDULED,
        server_default=AuctionStatus.SCHEDULED.value,
        index=True,
    )
    current_price: Mapped[Decimal] = mapped_column(Money)
    bid_count: Mapped[int] = mapped_column(default=0, server_default="0")
    winner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    winning_bid_amount: Mapped[Decimal | None] = mapped_column(Money)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    product: Mapped[Product] = relationship(lazy="raise")
    winner: Mapped[User | None] = relationship(lazy="raise")


class Bid(Base):
    """An accepted bid. Immutable: a database trigger rejects any UPDATE."""

    __tablename__ = "bids"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_bids_auction_id_created_at", "auction_id", text("created_at DESC")),
        Index("ix_bids_bidder_id_created_at", "bidder_id", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    auction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auctions.id", ondelete="CASCADE")
    )
    bidder_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )

    bidder: Mapped[User] = relationship(lazy="raise")
