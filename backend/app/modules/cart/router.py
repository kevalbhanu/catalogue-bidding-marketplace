import uuid

from fastapi import APIRouter

from app.core.dependencies import BuyerUser, CsrfProtected, DbSession
from app.schemas.order import CartItemAdd, CartItemUpdate, CartOut
from app.services import cart_service

router = APIRouter(prefix="/api/cart", tags=["cart"])

# Identity always comes from the session; bodies carry only a product and a quantity.


@router.get("", response_model=CartOut)
async def get_cart(buyer: BuyerUser, db: DbSession) -> CartOut:
    return await cart_service.get_cart(db, buyer)


@router.post("/items", response_model=CartOut)
async def add_item(
    data: CartItemAdd, buyer: BuyerUser, _csrf: CsrfProtected, db: DbSession
) -> CartOut:
    return await cart_service.add_item(db, buyer, data)


@router.patch("/items/{item_id}", response_model=CartOut)
async def update_item(
    item_id: uuid.UUID,
    data: CartItemUpdate,
    buyer: BuyerUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> CartOut:
    return await cart_service.update_item(db, buyer, item_id, data)


@router.delete("/items/{item_id}", response_model=CartOut)
async def remove_item(
    item_id: uuid.UUID, buyer: BuyerUser, _csrf: CsrfProtected, db: DbSession
) -> CartOut:
    return await cart_service.remove_item(db, buyer, item_id)


@router.delete("", response_model=CartOut)
async def clear_cart(buyer: BuyerUser, _csrf: CsrfProtected, db: DbSession) -> CartOut:
    return await cart_service.clear_cart(db, buyer)
