import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.models import ListingType, ProductStatus
from app.schemas.category import CategoryRef

# Money is NUMERIC(12,2) in PostgreSQL and Decimal here; JSON carries it as a string.
Money = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]
SpecValue = str | int | float | bool
MAX_SPECS = 30


def _check_specs(value: dict[str, SpecValue] | None) -> dict[str, SpecValue] | None:
    if value is None:
        return value
    if len(value) > MAX_SPECS:
        raise ValueError(f"at most {MAX_SPECS} specifications are allowed")
    for key, item in value.items():
        if not key.strip() or len(key) > 100:
            raise ValueError("specification names must be 1-100 characters")
        if isinstance(item, str) and len(item) > 500:
            raise ValueError("specification values must be at most 500 characters")
    return value


class ProductCreate(BaseModel):
    # extra="forbid": seller_id, status, slug etc. in the body are rejected (422).
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=20000)
    category_id: uuid.UUID
    specifications: dict[str, SpecValue] | None = None
    listing_type: ListingType
    price: Money | None = Field(default=None, gt=0)
    starting_price: Money | None = Field(default=None, gt=0)
    reserve_price: Money | None = Field(default=None, ge=0)
    buy_now_price: Money | None = Field(default=None, ge=0)
    stock: int = Field(ge=1, le=1_000_000)
    auction_start_at: AwareDatetime | None = None
    auction_end_at: AwareDatetime | None = None

    _specs = field_validator("specifications")(_check_specs)


class ProductUpdate(BaseModel):
    """Partial update: only fields present in the body change (nulls clear optionals)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=20000)
    category_id: uuid.UUID | None = None
    specifications: dict[str, SpecValue] | None = None
    listing_type: ListingType | None = None
    status: ProductStatus | None = None
    price: Money | None = Field(default=None, gt=0)
    starting_price: Money | None = Field(default=None, gt=0)
    reserve_price: Money | None = Field(default=None, ge=0)
    buy_now_price: Money | None = Field(default=None, ge=0)
    stock: int | None = Field(default=None, ge=1, le=1_000_000)
    # Orders change stock behind a seller's back, so a stock change is a compare-and-set:
    # it applies only if the current stock still equals what the seller saw.
    expected_stock: int | None = Field(default=None, ge=0, le=1_000_000)
    auction_start_at: AwareDatetime | None = None
    auction_end_at: AwareDatetime | None = None

    _specs = field_validator("specifications")(_check_specs)

    @model_validator(mode="after")
    def _required_fields_not_null(self) -> "ProductUpdate":
        if ("stock" in self.model_fields_set) != (
            "expected_stock" in self.model_fields_set
        ) or (self.stock is None) != (self.expected_stock is None):
            raise ValueError("stock and expected_stock must be sent together")
        for field in (
            "title",
            "description",
            "category_id",
            "listing_type",
            "status",
            "stock",
        ):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        return self


class ProductImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    image_url: str
    display_order: int
    is_primary: bool


class _ProductBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    category: CategoryRef
    listing_type: ListingType
    price: Money | None
    starting_price: Money | None
    buy_now_price: Money | None
    currency: str
    stock: int
    auction_end_at: datetime | None
    created_at: datetime


class ProductListItem(_ProductBase):
    primary_image_url: str | None


class ProductPublicDetail(_ProductBase):
    description: str
    specifications: dict[str, SpecValue] | None
    seller_name: str
    has_reserve_price: bool
    auction_start_at: datetime | None
    images: list[ProductImageOut]
    updated_at: datetime


class ProductManageListItem(ProductListItem):
    status: ProductStatus


class ProductManageDetail(ProductPublicDetail):
    """Owner/admin view: adds status, seller_id and the (private) reserve price."""

    status: ProductStatus
    seller_id: uuid.UUID
    reserve_price: Money | None


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


SortBy = Literal[
    "newest", "oldest", "price_low_to_high", "price_high_to_low", "ending_soon"
]


class ProductQuery(BaseModel):
    """Public catalogue query string. Unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    search: str | None = Field(default=None, min_length=1, max_length=100)
    category: str | None = Field(default=None, min_length=1, max_length=120)
    listing_type: ListingType | None = None
    min_price: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    max_price: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    sort_by: SortBy = "newest"
    sort_order: Literal["asc", "desc"] | None = None
    page: int = Field(default=1, ge=1, le=100_000)
    page_size: int = Field(default=12, ge=1, le=100)

    @model_validator(mode="after")
    def _price_range(self) -> "ProductQuery":
        if (
            self.min_price is not None
            and self.max_price is not None
            and self.min_price > self.max_price
        ):
            raise ValueError("min_price must not exceed max_price")
        return self


class SellerProductQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ProductStatus | None = None
    page: int = Field(default=1, ge=1, le=100_000)
    page_size: int = Field(default=12, ge=1, le=100)


class ImageOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_ids: list[uuid.UUID] = Field(max_length=50)
