import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, DomainValidationError, NotFoundError
from app.core.slug import slugify
from app.models import Category
from app.repositories import category_repository as categories
from app.schemas.category import CategoryCreate, CategoryUpdate


def _normalized_slug(value: str) -> str:
    slug = slugify(value)
    if not slug:
        raise DomainValidationError("Slug must contain letters or digits")
    return slug


async def _ensure_unique(
    session: AsyncSession,
    *,
    name: str | None,
    slug: str | None,
    exclude: uuid.UUID | None,
) -> None:
    if name is not None:
        other = await categories.get_by_name_ci(session, name)
        if other and other.id != exclude:
            raise ConflictError("A category with this name already exists")
    if slug is not None:
        other = await categories.get_by_slug(session, slug)
        if other and other.id != exclude:
            raise ConflictError("A category with this slug already exists")


async def list_public(session: AsyncSession) -> list[Category]:
    return await categories.list_categories(session, only_active=True)


async def list_all(session: AsyncSession) -> list[Category]:
    return await categories.list_categories(session, only_active=False)


async def get_public(session: AsyncSession, slug: str) -> Category:
    category = await categories.get_by_slug(session, slug)
    if category is None or not category.is_active:
        raise NotFoundError("Category not found")
    return category


async def create_category(session: AsyncSession, data: CategoryCreate) -> Category:
    slug = _normalized_slug(data.slug or data.name)
    await _ensure_unique(session, name=data.name, slug=slug, exclude=None)
    category = Category(
        name=data.name,
        slug=slug,
        description=data.description,
        is_active=data.is_active,
    )
    try:
        await categories.add(session, category)
        await session.commit()
    except IntegrityError:  # lost a race with a concurrent identical request
        await session.rollback()
        raise ConflictError("Category name or slug already exists") from None
    return category


async def update_category(
    session: AsyncSession, category_id: uuid.UUID, data: CategoryUpdate
) -> Category:
    category = await categories.get_by_id(session, category_id)
    if category is None:
        raise NotFoundError("Category not found")
    changes = data.model_dump(exclude_unset=True)
    if "slug" in changes:
        changes["slug"] = _normalized_slug(changes["slug"])
    await _ensure_unique(
        session,
        name=changes.get("name"),
        slug=changes.get("slug"),
        exclude=category.id,
    )
    for field, value in changes.items():
        setattr(category, field, value)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError("Category name or slug already exists") from None
    await session.refresh(category)
    return category


async def delete_category(session: AsyncSession, category_id: uuid.UUID) -> None:
    category = await categories.get_by_id(session, category_id)
    if category is None:
        raise NotFoundError("Category not found")
    if await categories.count_products(session, category.id):
        raise ConflictError(
            "Category still has products; deactivate it instead of deleting"
        )
    try:
        await categories.delete(session, category)
        await session.commit()
    except IntegrityError:  # a product was added concurrently; FK RESTRICT caught it
        await session.rollback()
        raise ConflictError(
            "Category still has products; deactivate it instead of deleting"
        ) from None
