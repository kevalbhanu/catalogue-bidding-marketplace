import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, status

from app.core.dependencies import BuyerUser, CsrfProtected, DbSession
from app.schemas.order import (
    AuctionPurchaseStatus,
    BuyNowRequest,
    OrderOut,
    PaymentRequest,
)
from app.schemas.product import Page
from app.services import order_service, payment_service

router = APIRouter(prefix="/api", tags=["orders"])

# A client-generated key makes a retried submit return the original order instead of
# creating another one. Optional for cart checkout, required for Buy Now (which has no
# emptied cart to stop a double submit); 8 to 64 characters.
_KEY = Header(alias="Idempotency-Key", min_length=8, max_length=64)
IdempotencyKey = Annotated[str | None, _KEY]
RequiredIdempotencyKey = Annotated[str, _KEY]


@router.post("/checkout", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def checkout(
    buyer: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> OrderOut:
    return await order_service.checkout_cart(db, buyer, idempotency_key)


@router.post(
    "/checkout/buy-now", response_model=OrderOut, status_code=status.HTTP_201_CREATED
)
async def buy_now(
    data: BuyNowRequest,
    buyer: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
    idempotency_key: RequiredIdempotencyKey,
) -> OrderOut:
    return await order_service.buy_now(db, buyer, data, idempotency_key)


@router.get("/checkout/auctions/{product_id}", response_model=AuctionPurchaseStatus)
async def auction_purchase_status(
    product_id: uuid.UUID, buyer: BuyerUser, db: DbSession
) -> AuctionPurchaseStatus:
    return await order_service.auction_purchase_status(db, buyer, product_id)


@router.post(
    "/checkout/auctions/{product_id}",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
)
async def checkout_auction(
    product_id: uuid.UUID, buyer: BuyerUser, _csrf: CsrfProtected, db: DbSession
) -> OrderOut:
    return await order_service.checkout_auction(db, buyer, product_id)


@router.get("/orders", response_model=Page[OrderOut])
async def list_orders(
    buyer: BuyerUser,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
) -> Page[OrderOut]:
    return await order_service.list_orders(db, buyer, page, page_size)


@router.get("/orders/{order_id}", response_model=OrderOut)
async def get_order(order_id: uuid.UUID, buyer: BuyerUser, db: DbSession) -> OrderOut:
    return await order_service.get_order(db, buyer, order_id)


@router.post("/orders/{order_id}/pay", response_model=OrderOut)
async def pay_order(
    order_id: uuid.UUID,
    data: PaymentRequest,
    buyer: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> OrderOut:
    return await payment_service.pay_order(db, buyer, order_id, data)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(
    order_id: uuid.UUID, buyer: BuyerUser, _csrf: CsrfProtected, db: DbSession
) -> OrderOut:
    return await order_service.cancel_order(db, buyer, order_id)
