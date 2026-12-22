import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import OrderStatus, PaymentStatus
from app.schemas.product import Money

MAX_QUANTITY = 10_000


class _Strict(BaseModel):
    """Request bodies reject unknown fields: prices, totals, user ids are never read."""

    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------------ cart
class CartItemAdd(_Strict):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_QUANTITY)


class CartItemUpdate(_Strict):
    quantity: int = Field(ge=1, le=MAX_QUANTITY)


class CartItemOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    title: str
    image_url: str | None
    currency: str
    unit_price: Decimal | None  # current catalogue price; never stored in the cart
    quantity: int
    line_total: Decimal | None
    available_stock: int
    available: bool
    issue: str | None  # why this line cannot be purchased right now


class CartOut(BaseModel):
    items: list[CartItemOut]
    item_count: int
    subtotal: Decimal
    total: Decimal
    currency: str
    can_checkout: bool


# ---------------------------------------------------------------------- orders
class BuyNowRequest(_Strict):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_QUANTITY)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID | None
    product_title_snapshot: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    currency: str


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_number: str
    status: OrderStatus
    payment_status: PaymentStatus
    subtotal: Decimal
    total_amount: Decimal
    currency: str
    is_auction_order: bool
    created_at: datetime
    updated_at: datetime
    paid_at: datetime | None
    items: list[OrderItemOut]


class PaymentRequest(_Strict):
    """Simulated payment. The amount and currency must match the stored order; the
    outcome switch exists only so tests and demos can exercise both branches."""

    amount: Money
    currency: str = Field(min_length=3, max_length=3)
    simulate: Literal["SUCCESS", "FAILURE"] = "SUCCESS"


class AuctionPurchaseStatus(BaseModel):
    eligible: bool
    reason: str | None
    amount: Decimal | None
    currency: str | None
    order_id: uuid.UUID | None  # the buyer's live order for this auction, if any
