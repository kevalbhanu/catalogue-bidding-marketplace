import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.product import Money, Product, _enum


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class Cart(TimestampMixin, Base):
    """One cart per buyer. It holds quantities only: prices are always read live."""

    __tablename__ = "carts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    items: Mapped[list["CartItem"]] = relationship(
        lazy="raise",
        order_by="CartItem.created_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class CartItem(TimestampMixin, Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        UniqueConstraint("cart_id", "product_id", name="uq_cart_items_cart_product"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    cart_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("carts.id", ondelete="CASCADE")
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    quantity: Mapped[int]
    product: Mapped[Product] = relationship(lazy="raise")


class Order(TimestampMixin, Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("subtotal >= 0 AND total_amount >= 0", name="amounts_valid"),
        CheckConstraint("currency = 'INR'", name="currency_inr"),
        # Status and payment state can never contradict each other.
        CheckConstraint(
            "(status = 'CONFIRMED') = (payment_status = 'SUCCEEDED')"
            " AND (status <> 'PENDING_PAYMENT' OR payment_status = 'PENDING')"
            " AND ((paid_at IS NOT NULL) = (payment_status = 'SUCCEEDED'))",
            name="status_matches_payment",
        ),
        UniqueConstraint(
            "buyer_id", "idempotency_key", name="uq_orders_buyer_idempotency_key"
        ),
        # An auction can have at most one live (non-cancelled) order.
        Index(
            "uq_orders_one_live_order_per_auction",
            "auction_id",
            unique=True,
            postgresql_where=text("auction_id IS NOT NULL AND status <> 'CANCELLED'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # RESTRICT: a buyer with order history cannot be deleted.
    buyer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    order_number: Mapped[str] = mapped_column(String(24), unique=True)
    status: Mapped[OrderStatus] = mapped_column(
        _enum(OrderStatus, "status"),
        default=OrderStatus.PENDING_PAYMENT,
        server_default=OrderStatus.PENDING_PAYMENT.value,
        index=True,
    )
    payment_status: Mapped[PaymentStatus] = mapped_column(
        _enum(PaymentStatus, "payment_status"),
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    subtotal: Mapped[Decimal] = mapped_column(Money)
    total_amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    auction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("auctions.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list["OrderItem"]] = relationship(
        lazy="raise",
        order_by="OrderItem.created_at",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def is_auction_order(self) -> bool:
        return self.auction_id is not None


class OrderItem(Base):
    """Purchase-time snapshot: later product edits never rewrite order history."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint(
            "line_total = quantity * unit_price", name="line_total_matches"
        ),
        CheckConstraint("currency = 'INR'", name="currency_inr"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), index=True
    )
    # SET NULL: removing a product keeps the order line (the snapshot stays readable).
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), index=True
    )
    seller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    product_title_snapshot: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Money)
    line_total: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=text("now()")
    )


class MockPayment(TimestampMixin, Base):
    """A simulated payment attempt. No card data of any kind is collected or stored."""

    __tablename__ = "mock_payments"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        CheckConstraint("status <> 'PENDING'", name="status_final"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # unique: an order is payable once, so it has at most one payment record.
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), unique=True
    )
    provider_reference: Mapped[str] = mapped_column(String(40), unique=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[PaymentStatus] = mapped_column(_enum(PaymentStatus, "status"))


__all__ = [
    "Cart",
    "CartItem",
    "MockPayment",
    "Order",
    "OrderItem",
    "OrderStatus",
    "PaymentStatus",
]
