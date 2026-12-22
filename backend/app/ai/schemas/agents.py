"""Typed contracts of the two agents: what the model must return, what tools return and
what the API sends back. Model-facing schemas avoid free-form dictionaries because
structured output works most reliably with plain lists, enums and scalars."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.schemas.rag import Citation

# --- Search Agent -----------------------------------------------------------------------


class SearchPlan(BaseModel):
    """The model's reading of the buyer's message. It chooses tools; it never acts."""

    intent: Literal[
        "SEARCH", "COMPARE", "EDUCATION", "CLARIFY", "ACTION_REQUEST", "OFF_TOPIC"
    ]
    keywords: list[str] = Field(default_factory=list, max_length=3)
    category_slug: str | None = None
    listing_type: Literal["FIXED_PRICE", "AUCTION"] | None = None
    min_price: float | None = Field(default=None, ge=0)
    max_price: float | None = Field(default=None, ge=0)
    sort_by: (
        Literal["newest", "price_low_to_high", "price_high_to_low", "ending_soon"]
        | None
    ) = None
    in_stock_only: bool = False
    compare_product_ids: list[str] = Field(default_factory=list, max_length=4)
    education_query: str | None = Field(default=None, max_length=500)
    clarifying_question: str | None = Field(default=None, max_length=500)


class SearchReply(BaseModel):
    message: str = Field(min_length=1, max_length=3000)
    recommended_product_ids: list[str] = Field(default_factory=list, max_length=8)
    citations: list[Citation] = Field(default_factory=list, max_length=10)


class ProductCard(BaseModel):
    """Live catalogue facts for one product, read from the database by a tool."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    category: str
    category_slug: str
    listing_type: str
    price: str  # fixed price, or the current bid for a running auction (INR)
    currency: str
    stock: int
    auction_status: str | None = None
    bid_count: int | None = None
    auction_end_at: datetime | None = None
    primary_image_url: str | None = None
    specifications: dict[str, str | int | float | bool] | None = None
    description_excerpt: str | None = None


class SourceOut(BaseModel):
    chunk_id: str
    source: str
    title: str
    quote: str | None = None


class SearchAgentResponse(BaseModel):
    thread_id: uuid.UUID
    intent: str
    message: str
    products: list[ProductCard]
    sources: list[SourceOut]
    warnings: list[str]


# --- Listing Agent ----------------------------------------------------------------------


class SpecItem(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=500)


class ListingExtraction(BaseModel):
    """Only what the seller explicitly stated. Everything else must stay null."""

    intent: Literal[
        "DRAFT", "IMPROVE_DESCRIPTION", "QUESTION", "ACTION_REQUEST", "OFF_TOPIC"
    ]
    title: str | None = Field(default=None, max_length=200)
    seller_description: str | None = Field(default=None, max_length=5000)
    category_name: str | None = Field(default=None, max_length=100)
    listing_type: Literal["FIXED_PRICE", "AUCTION"] | None = None
    price: float | None = None
    starting_price: float | None = None
    reserve_price: float | None = None
    buy_now_price: float | None = None
    stock: int | None = None
    auction_start_at: str | None = None  # ISO-8601 with offset, only if stated
    auction_end_at: str | None = None
    specifications: list[SpecItem] = Field(default_factory=list, max_length=30)
    question: str | None = Field(default=None, max_length=500)


class DescriptionDraft(BaseModel):
    description: str = Field(min_length=1, max_length=5000)


class ListingDraft(BaseModel):
    """The draft a seller reviews. Nothing here has been saved as a product."""

    title: str | None = None
    description: str | None = None
    category_name: str | None = None
    category_id: uuid.UUID | None = None
    listing_type: str | None = None
    price: str | None = None
    starting_price: str | None = None
    reserve_price: str | None = None
    buy_now_price: str | None = None
    stock: int | None = None
    auction_start_at: str | None = None
    auction_end_at: str | None = None
    specifications: dict[str, str] = Field(default_factory=dict)


class ListingAgentResponse(BaseModel):
    thread_id: uuid.UUID
    intent: str
    message: str
    draft: ListingDraft
    ready: bool  # complete and valid: the seller may now submit it in the listing form
    missing: list[str]
    errors: list[str]
    sources: list[SourceOut]
    warnings: list[str]


class ThreadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    role: str
    content: str
    created_at: datetime


class ThreadDetail(BaseModel):
    thread: ThreadOut
    messages: list[MessageOut]
    draft: ListingDraft | None = None  # listing threads only


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    thread_id: uuid.UUID | None = None  # omit to start a new conversation


class ListingChatRequest(ChatRequest):
    # Seed the draft from one of the seller's own products (to improve its description).
    product_id: uuid.UUID | None = None
