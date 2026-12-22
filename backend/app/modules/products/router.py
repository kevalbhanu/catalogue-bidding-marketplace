import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.dependencies import (
    CsrfProtected,
    DbSession,
    SellerOrAdminUser,
    SellerUser,
)
from app.modules.products.images import router as images_router
from app.schemas.product import (
    Page,
    ProductCreate,
    ProductListItem,
    ProductManageDetail,
    ProductManageListItem,
    ProductPublicDetail,
    ProductQuery,
    ProductUpdate,
    SellerProductQuery,
)
from app.services import product_service

router = APIRouter(prefix="/api", tags=["products"])
router.include_router(images_router)


@router.get("/products", response_model=Page[ProductListItem])
async def list_products(
    query: Annotated[ProductQuery, Query()], db: DbSession
) -> Page[ProductListItem]:
    return await product_service.search_public(db, query)


@router.get("/seller/products", response_model=Page[ProductManageListItem])
async def list_seller_products(
    query: Annotated[SellerProductQuery, Query()], seller: SellerUser, db: DbSession
) -> Page[ProductManageListItem]:
    return await product_service.list_for_seller(db, seller, query)


@router.post(
    "/products", response_model=ProductManageDetail, status_code=status.HTTP_201_CREATED
)
async def create_product(
    data: ProductCreate, seller: SellerUser, _csrf: CsrfProtected, db: DbSession
) -> ProductManageDetail:
    product = await product_service.create_product(db, seller, data)
    return ProductManageDetail.model_validate(product)


@router.get("/products/{product_id}", response_model=ProductPublicDetail)
async def get_product(product_id: uuid.UUID, db: DbSession) -> ProductPublicDetail:
    return ProductPublicDetail.model_validate(
        await product_service.get_public(db, product_id)
    )


@router.get("/products/{product_id}/manage", response_model=ProductManageDetail)
async def get_managed_product(
    product_id: uuid.UUID, user: SellerOrAdminUser, db: DbSession
) -> ProductManageDetail:
    return ProductManageDetail.model_validate(
        await product_service.get_managed(db, user, product_id)
    )


@router.patch("/products/{product_id}", response_model=ProductManageDetail)
async def update_product(
    product_id: uuid.UUID,
    data: ProductUpdate,
    user: SellerOrAdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> ProductManageDetail:
    return ProductManageDetail.model_validate(
        await product_service.update_product(db, user, product_id, data)
    )


@router.delete("/products/{product_id}", response_model=ProductManageDetail)
async def archive_product(
    product_id: uuid.UUID, user: SellerOrAdminUser, _csrf: CsrfProtected, db: DbSession
) -> ProductManageDetail:
    """Soft delete: sets status ARCHIVED and returns the product. Idempotent."""
    return ProductManageDetail.model_validate(
        await product_service.archive_product(db, user, product_id)
    )
