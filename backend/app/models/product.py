import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.category import Category
from app.models.user import User


class ListingType(StrEnum):
    FIXED_PRICE = "FIXED_PRICE"
    AUCTION = "AUCTION"


class ProductStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


# Enums are stored as VARCHAR + CHECK (not native PG enums) so migrations and
# downgrades never have to create or drop shared database types.
def _enum(enum_class: type[StrEnum], name: str) -> Enum:
    return Enum(
        enum_class, name=name, native_enum=False, length=20, create_constraint=True
    )


Money = Numeric(12, 2)


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("stock >= 0", name="stock_non_negative"),
        CheckConstraint("currency = 'INR'", name="currency_inr"),
        CheckConstraint(
            "(price IS NULL OR price > 0) AND (starting_price IS NULL OR starting_price > 0)"
            " AND (reserve_price IS NULL OR reserve_price >= 0)"
            " AND (buy_now_price IS NULL OR buy_now_price >= 0)",
            name="amounts_valid",
        ),
        CheckConstraint(
            "listing_type <> 'FIXED_PRICE' OR (price IS NOT NULL AND starting_price IS NULL"
            " AND reserve_price IS NULL AND buy_now_price IS NULL"
            " AND auction_start_at IS NULL AND auction_end_at IS NULL)",
            name="fixed_price_shape",
        ),
        CheckConstraint(
            "listing_type <> 'AUCTION' OR (price IS NULL AND starting_price IS NOT NULL"
            " AND auction_start_at IS NOT NULL AND auction_end_at IS NOT NULL"
            " AND (reserve_price IS NULL OR reserve_price >= starting_price)"
            " AND (buy_now_price IS NULL OR buy_now_price > starting_price))",
            name="auction_shape",
        ),
        CheckConstraint(
            "auction_start_at IS NULL OR auction_end_at IS NULL"
            " OR auction_end_at > auction_start_at",
            name="auction_dates_ordered",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # RESTRICT: removing a seller or category must never silently delete products.
    seller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str] = mapped_column(Text)
    specifications: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    listing_type: Mapped[ListingType] = mapped_column(
        _enum(ListingType, "listing_type"), index=True
    )
    status: Mapped[ProductStatus] = mapped_column(
        _enum(ProductStatus, "status"),
        default=ProductStatus.DRAFT,
        server_default=ProductStatus.DRAFT.value,
        index=True,
    )
    price: Mapped[Decimal | None] = mapped_column(Money, index=True)
    starting_price: Mapped[Decimal | None] = mapped_column(Money)
    reserve_price: Mapped[Decimal | None] = mapped_column(Money)
    buy_now_price: Mapped[Decimal | None] = mapped_column(Money)
    stock: Mapped[int]
    # Single-currency marketplace: every amount is Indian rupees.
    currency: Mapped[str] = mapped_column(
        String(3), default="INR", server_default="INR"
    )
    auction_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auction_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )

    # Overrides the mixin column only to add an index for "newest" sorting.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True
    )

    # lazy="raise": repositories load what they need explicitly, so async code
    # never hits a hidden lazy load.
    category: Mapped[Category] = relationship(lazy="raise")
    seller: Mapped[User] = relationship(lazy="raise")
    images: Mapped[list["ProductImage"]] = relationship(
        lazy="raise",
        order_by="(ProductImage.display_order, ProductImage.created_at)",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def primary_image_url(self) -> str | None:
        primary = next((i for i in self.images if i.is_primary), None)
        chosen = primary or (self.images[0] if self.images else None)
        return chosen.image_url if chosen else None

    @property
    def has_reserve_price(self) -> bool:
        return self.reserve_price is not None

    @property
    def seller_name(self) -> str:
        return self.seller.full_name


class ProductImage(Base):
    __tablename__ = "product_images"
    __table_args__ = (
        # At most one primary image per product, enforced by the database.
        Index(
            "uq_product_images_one_primary",
            "product_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    image_url: Mapped[str] = mapped_column(String(500))
    display_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_primary: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
