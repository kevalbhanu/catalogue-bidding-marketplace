import uuid

from fastapi import APIRouter, status

from app.core.dependencies import AdminUser, CsrfProtected, DbSession
from app.schemas.category import (
    CategoryAdmin,
    CategoryCreate,
    CategoryPublic,
    CategoryUpdate,
)
from app.services import category_service

router = APIRouter(prefix="/api", tags=["categories"])


@router.get("/categories", response_model=list[CategoryPublic])
async def list_categories(db: DbSession) -> list[CategoryPublic]:
    return [
        CategoryPublic.model_validate(c) for c in await category_service.list_public(db)
    ]


@router.get("/categories/{slug}", response_model=CategoryPublic)
async def get_category(slug: str, db: DbSession) -> CategoryPublic:
    return CategoryPublic.model_validate(await category_service.get_public(db, slug))


@router.get("/admin/categories", response_model=list[CategoryAdmin])
async def list_all_categories(_admin: AdminUser, db: DbSession) -> list[CategoryAdmin]:
    return [
        CategoryAdmin.model_validate(c) for c in await category_service.list_all(db)
    ]


@router.post(
    "/categories", response_model=CategoryAdmin, status_code=status.HTTP_201_CREATED
)
async def create_category(
    data: CategoryCreate, _admin: AdminUser, _csrf: CsrfProtected, db: DbSession
) -> CategoryAdmin:
    return CategoryAdmin.model_validate(
        await category_service.create_category(db, data)
    )


@router.patch("/categories/{category_id}", response_model=CategoryAdmin)
async def update_category(
    category_id: uuid.UUID,
    data: CategoryUpdate,
    _admin: AdminUser,
    _csrf: CsrfProtected,
    db: DbSession,
) -> CategoryAdmin:
    return CategoryAdmin.model_validate(
        await category_service.update_category(db, category_id, data)
    )


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_category(
    category_id: uuid.UUID, _admin: AdminUser, _csrf: CsrfProtected, db: DbSession
) -> None:
    await category_service.delete_category(db, category_id)
