import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, status

from app.core.config import Settings, get_settings
from app.core.dependencies import CsrfProtected, DbSession, SellerOrAdminUser
from app.schemas.product import ImageOrder, ProductManageDetail
from app.services import image_service

router = APIRouter()
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.post(
    "/products/{product_id}/images",
    response_model=ProductManageDetail,
    status_code=status.HTTP_201_CREATED,
)
async def upload_image(
    product_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: SellerOrAdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
) -> ProductManageDetail:
    product = await image_service.add_image(db, settings, user, product_id, file)
    return ProductManageDetail.model_validate(product)


# Declared before the {image_id} routes so "order" is never parsed as an id.
@router.put("/products/{product_id}/images/order", response_model=ProductManageDetail)
async def reorder_images(
    product_id: uuid.UUID,
    data: ImageOrder,
    user: SellerOrAdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> ProductManageDetail:
    product = await image_service.reorder(db, user, product_id, data.image_ids)
    return ProductManageDetail.model_validate(product)


@router.put(
    "/products/{product_id}/images/{image_id}/primary",
    response_model=ProductManageDetail,
)
async def make_primary(
    product_id: uuid.UUID,
    image_id: uuid.UUID,
    user: SellerOrAdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> ProductManageDetail:
    product = await image_service.set_primary(db, user, product_id, image_id)
    return ProductManageDetail.model_validate(product)


@router.delete(
    "/products/{product_id}/images/{image_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_image(
    product_id: uuid.UUID,
    image_id: uuid.UUID,
    user: SellerOrAdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
    settings: SettingsDep,
) -> None:
    await image_service.delete_image(db, settings, user, product_id, image_id)
