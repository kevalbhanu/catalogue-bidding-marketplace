import struct
import zlib
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.models import RoleName
from app.services import image_service
from tests.helpers import make_category, product_payload, sign_in

SELLER = (RoleName.SELLER,)
UPLOAD_ROOT = Path(get_settings().upload_dir) / "products"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def png_bytes() -> bytes:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", pixels)
        + _chunk(b"IEND", b"")
    )


def jpeg_bytes() -> bytes:
    return (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
    )


def webp_bytes() -> bytes:
    body = b"WEBPVP8 " + struct.pack("<I", 10) + b"\x00" * 10
    return b"RIFF" + struct.pack("<I", len(body)) + body


GOOD = {
    "image/png": ("a.png", png_bytes),
    "image/jpeg": ("a.jpg", jpeg_bytes),
    "image/webp": ("a.webp", webp_bytes),
}


@pytest.fixture
async def product(client: AsyncClient, session_maker):
    category = await make_category(session_maker, "Electronics")
    headers = await sign_in(client, session_maker, "owner@example.com", SELLER)
    response = await client.post(
        "/api/products", json=product_payload(category.id), headers=headers
    )
    return {"id": response.json()["id"], "headers": headers}


async def upload(
    client, product, content=None, name="pic.png", mime="image/png", headers=None
):
    return await client.post(
        f"/api/products/{product['id']}/images",
        files={"file": (name, content if content is not None else png_bytes(), mime)},
        headers=headers or product["headers"],
    )


def stored_files() -> set[str]:
    return {p.name for p in UPLOAD_ROOT.glob("*")} if UPLOAD_ROOT.exists() else set()


@pytest.mark.parametrize("mime", list(GOOD))
async def test_valid_images_are_stored_and_served(client, product, mime) -> None:
    name, factory = GOOD[mime]
    response = await upload(client, product, factory(), name, mime)
    assert response.status_code == 201, response.text
    image = response.json()["images"][0]
    assert image["is_primary"] is True and image["display_order"] == 0
    url = image["image_url"]
    assert url.startswith("/uploads/products/")
    assert url.endswith(
        {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    )
    served = await client.get(url)
    assert served.status_code == 200
    assert served.headers["content-type"] == mime
    assert served.content == factory()


async def test_stored_name_ignores_client_filename_and_never_leaks_paths(
    client, product
) -> None:
    response = await upload(client, product, name="../../../etc/passwd.png")
    body = response.text
    assert response.status_code == 201
    assert "passwd" not in body and str(UPLOAD_ROOT) not in body and "\\" not in body
    filename = response.json()["images"][0]["image_url"].rsplit("/", 1)[1]
    assert len(filename) == 36 and (UPLOAD_ROOT / filename).is_file()


async def test_only_the_product_upload_folder_is_served(client, product) -> None:
    await upload(client, product)
    assert (await client.get("/uploads/products/../secret.txt")).status_code == 404
    assert (await client.get("/uploads/products/%2e%2e/x")).status_code == 404
    assert (await client.get("/uploads/")).status_code == 404


async def test_rejects_unsupported_declared_type(client, product) -> None:
    response = await upload(client, product, b"GIF89a....", "a.gif", "image/gif")
    assert response.status_code == 415
    assert (
        await upload(client, product, b"<svg/>", "a.svg", "image/svg+xml")
    ).status_code == 415


@pytest.mark.parametrize(
    "content",
    [
        b"this is plain text pretending to be a png",
        b"<html><script>alert(1)</script></html>",
        b"",
        png_bytes()[:20],  # truncated PNG
        jpeg_bytes()[:-2],  # JPEG without end marker
        b"RIFF\x04\x00\x00\x00WEBP",  # WebP header, no payload
    ],
)
async def test_rejects_files_whose_content_is_not_an_image(
    client, product, content
) -> None:
    before = stored_files()
    response = await upload(client, product, content, "photo.png", "image/png")
    assert response.status_code == 415
    assert stored_files() == before  # nothing written


async def test_rejects_oversized_files(client, product) -> None:
    big = png_bytes() + b"\x00" * (get_settings().max_upload_bytes + 10)
    before = stored_files()
    response = await upload(client, product, big)
    assert response.status_code == 413
    assert stored_files() == before


async def test_enforces_maximum_image_count(client, product) -> None:
    for _ in range(get_settings().max_images_per_product):
        assert (await upload(client, product)).status_code == 201
    over = await upload(client, product)
    assert over.status_code == 409


async def test_first_image_is_primary_and_primary_can_move(client, product) -> None:
    first = (await upload(client, product)).json()["images"][0]
    second_body = (
        await upload(client, product, jpeg_bytes(), "b.jpg", "image/jpeg")
    ).json()
    second = second_body["images"][1]
    assert [i["is_primary"] for i in second_body["images"]] == [True, False]
    assert second_body["images"][1]["display_order"] == 1
    moved = await client.put(
        f"/api/products/{product['id']}/images/{second['id']}/primary",
        headers=product["headers"],
    )
    images = moved.json()["images"]
    assert [i["is_primary"] for i in images] == [False, True]
    assert images[0]["id"] == first["id"]


async def test_reorder_images(client, product) -> None:
    ids = [(await upload(client, product)).json()["images"][-1]["id"] for _ in range(3)]
    reversed_ids = ids[::-1]
    response = await client.put(
        f"/api/products/{product['id']}/images/order",
        json={"image_ids": reversed_ids},
        headers=product["headers"],
    )
    assert response.status_code == 200
    assert [i["id"] for i in response.json()["images"]] == reversed_ids
    assert [i["display_order"] for i in response.json()["images"]] == [0, 1, 2]
    for bad in (
        ids[:2],
        ids + ids[:1],
        [*ids[:2], "00000000-0000-0000-0000-000000000000"],
    ):
        invalid = await client.put(
            f"/api/products/{product['id']}/images/order",
            json={"image_ids": bad},
            headers=product["headers"],
        )
        assert invalid.status_code == 422


async def test_delete_image_removes_only_that_image_and_file(client, product) -> None:
    bodies = [(await upload(client, product)).json() for _ in range(3)]
    images = bodies[-1]["images"]
    primary, middle, last = images
    files_before = stored_files()
    response = await client.delete(
        f"/api/products/{product['id']}/images/{primary['id']}",
        headers=product["headers"],
    )
    assert response.status_code == 204
    remaining = (await client.get(f"/api/products/{product['id']}/manage")).json()[
        "images"
    ]
    assert [i["id"] for i in remaining] == [middle["id"], last["id"]]
    assert [i["display_order"] for i in remaining] == [0, 1]
    assert remaining[0]["is_primary"] is True  # promoted
    assert len(stored_files()) == len(files_before) - 1
    assert (await client.get(primary["image_url"])).status_code == 404
    assert (await client.get(middle["image_url"])).status_code == 200


async def test_delete_unknown_image_is_404(client, product) -> None:
    response = await client.delete(
        f"/api/products/{product['id']}/images/00000000-0000-0000-0000-000000000000",
        headers=product["headers"],
    )
    assert response.status_code == 404


async def test_other_sellers_cannot_change_images_but_admins_can(
    client, session_maker, product
) -> None:
    image = (await upload(client, product)).json()["images"][0]
    base = f"/api/products/{product['id']}/images"
    other = await sign_in(client, session_maker, "other@example.com", SELLER)
    assert (await upload(client, product, headers=other)).status_code == 404
    assert (
        await client.delete(f"{base}/{image['id']}", headers=other)
    ).status_code == 404
    assert (
        await client.put(f"{base}/{image['id']}/primary", headers=other)
    ).status_code == 404
    assert (
        await client.put(
            f"{base}/order", json={"image_ids": [image["id"]]}, headers=other
        )
    ).status_code == 404
    buyer = await sign_in(client, session_maker, "b@example.com", (RoleName.BUYER,))
    assert (await upload(client, product, headers=buyer)).status_code == 403
    admin = await sign_in(client, session_maker, "admin@example.com", (RoleName.ADMIN,))
    assert (await upload(client, product, headers=admin)).status_code == 201
    assert (
        await client.delete(f"{base}/{image['id']}", headers=admin)
    ).status_code == 204


async def test_image_writes_require_csrf_and_authentication(client, product) -> None:
    anonymous = await client.post(
        f"/api/products/{product['id']}/images",
        files={"file": ("a.png", png_bytes(), "image/png")},
    )
    assert anonymous.status_code in (401, 403)
    no_csrf = await client.post(
        f"/api/products/{product['id']}/images",
        files={"file": ("a.png", png_bytes(), "image/png")},
    )
    assert no_csrf.status_code == 403


async def test_file_is_removed_when_the_database_write_fails(
    client, product, monkeypatch
) -> None:
    before = stored_files()

    async def boom(self):
        raise RuntimeError("database down")

    from sqlalchemy.ext.asyncio import AsyncSession

    monkeypatch.setattr(AsyncSession, "commit", boom)
    with pytest.raises(RuntimeError):
        await upload(client, product)
    monkeypatch.undo()
    assert stored_files() == before  # orphan cleaned up


async def test_primary_images_are_used_in_catalogue_cards(client, product) -> None:
    await upload(client, product)
    await client.patch(
        f"/api/products/{product['id']}",
        json={"status": "ACTIVE"},
        headers=product["headers"],
    )
    item = (await client.get("/api/products")).json()["items"][0]
    detail = (await client.get(f"/api/products/{product['id']}")).json()
    assert item["primary_image_url"] == detail["images"][0]["image_url"]


def test_detect_image_type_unit() -> None:
    assert image_service.detect_image_type(png_bytes()) == "image/png"
    assert image_service.detect_image_type(jpeg_bytes()) == "image/jpeg"
    assert image_service.detect_image_type(webp_bytes()) == "image/webp"
    assert image_service.detect_image_type(b"GIF89a") is None
