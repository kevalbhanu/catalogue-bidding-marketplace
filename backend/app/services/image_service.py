import asyncio
import logging
import re
import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    ConflictError,
    DomainValidationError,
    NotFoundError,
    PayloadTooLargeError,
    UnsupportedMediaError,
)
from app.models import Product, ProductImage, User
from app.repositories import product_repository as products
from app.services.product_service import authorize_owner

logger = logging.getLogger(__name__)

URL_PREFIX = "/uploads/products"
ALLOWED_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
_STORED_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp)$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_END = b"IEND\xaeB`\x82"


def detect_image_type(data: bytes) -> str | None:
    """Return the real MIME type from the file's bytes, or None if not a valid image.

    Checks the magic number plus a cheap structural marker (so a bare header with
    junk after it is rejected). It does not decode pixels; see docs/known-limitations-and-future-improvements.md.
    """
    if data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data[-64:]:
        return "image/jpeg"
    if (
        data.startswith(_PNG_SIGNATURE)
        and data[12:16] == b"IHDR"
        and data.rstrip(b"\x00").endswith(_PNG_END)
    ):
        return "image/png"
    if (
        len(data) > 12
        and data[:4] == b"RIFF"
        and data[8:12] == b"WEBP"
        and int.from_bytes(data[4:8], "little") + 8 <= len(data)
    ):
        return "image/webp"
    return None


def _upload_root(settings: Settings) -> Path:
    return Path(settings.upload_dir).resolve() / "products"


def _stored_path(settings: Settings, image_url: str) -> Path | None:
    """Map a stored URL back to a file, only if it is exactly one of our filenames."""
    name = image_url.removeprefix(f"{URL_PREFIX}/")
    return _upload_root(settings) / name if _STORED_NAME.match(name) else None


def _remove_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove orphaned upload %s", path.name)


async def _locked_product(
    session: AsyncSession, user: User, product_id: uuid.UUID
) -> Product:
    # FOR UPDATE serialises concurrent image changes on one product (count/order/primary).
    return authorize_owner(
        user, await products.get(session, product_id, for_update=True)
    )


def _renumber(images: list[ProductImage]) -> None:
    for index, image in enumerate(images):
        image.display_order = index


async def add_image(
    session: AsyncSession,
    settings: Settings,
    user: User,
    product_id: uuid.UUID,
    upload: UploadFile,
) -> Product:
    product = await _locked_product(session, user, product_id)
    if len(product.images) >= settings.max_images_per_product:
        raise ConflictError(
            f"A product can have at most {settings.max_images_per_product} images"
        )
    if upload.content_type not in ALLOWED_TYPES:
        raise UnsupportedMediaError("Only JPEG, PNG and WebP images are accepted")
    data = await upload.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise PayloadTooLargeError(
            f"Image exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB limit"
        )
    actual = detect_image_type(data)
    if actual is None:
        raise UnsupportedMediaError(
            "File content is not a valid JPEG, PNG or WebP image"
        )

    # The client's filename is ignored entirely; the stored name is server-generated.
    filename = f"{uuid.uuid4().hex}{ALLOWED_TYPES[actual]}"
    root = _upload_root(settings)
    path = root / filename
    await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(path.write_bytes, data)
    try:
        product.images.append(
            ProductImage(
                image_url=f"{URL_PREFIX}/{filename}",
                display_order=len(product.images),
                is_primary=not product.images,
            )
        )
        await session.commit()
    except BaseException:
        await session.rollback()
        _remove_file(path)  # never leave a file the database does not know about
        raise
    return await _reload(session, product.id)


async def _reload(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await products.get(session, product_id)
    assert product is not None
    return product


def _find_image(product: Product, image_id: uuid.UUID) -> ProductImage:
    image = next((i for i in product.images if i.id == image_id), None)
    if image is None:
        raise NotFoundError("Image not found")
    return image


async def set_primary(
    session: AsyncSession, user: User, product_id: uuid.UUID, image_id: uuid.UUID
) -> Product:
    product = await _locked_product(session, user, product_id)
    target = _find_image(product, image_id)
    for image in product.images:
        image.is_primary = False
    await session.flush()  # clear the old primary first: the partial unique index
    target.is_primary = True
    await session.commit()
    return await _reload(session, product.id)


async def reorder(
    session: AsyncSession,
    user: User,
    product_id: uuid.UUID,
    image_ids: list[uuid.UUID],
) -> Product:
    product = await _locked_product(session, user, product_id)
    by_id = {image.id: image for image in product.images}
    if len(image_ids) != len(set(image_ids)) or set(image_ids) != set(by_id):
        raise DomainValidationError(
            "image_ids must list every image of the product once"
        )
    _renumber([by_id[i] for i in image_ids])
    await session.commit()
    return await _reload(session, product.id)


async def delete_image(
    session: AsyncSession,
    settings: Settings,
    user: User,
    product_id: uuid.UUID,
    image_id: uuid.UUID,
) -> None:
    product = await _locked_product(session, user, product_id)
    image = _find_image(product, image_id)
    path = _stored_path(settings, image.image_url)
    remaining = [i for i in product.images if i.id != image.id]
    product.images.remove(image)  # delete-orphan removes exactly this row
    await (
        session.flush()
    )  # delete first: the old primary must go before a new one is set
    _renumber(remaining)
    if image.is_primary and remaining:
        remaining[0].is_primary = True
    await session.commit()
    _remove_file(path)  # after commit: a failed commit must keep the file
