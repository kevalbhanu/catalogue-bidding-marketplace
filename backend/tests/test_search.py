from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient

from app.models import ListingType, RoleName
from tests.helpers import create_user, insert_product, make_category

NOW = datetime.now(UTC)


@pytest.fixture
async def catalogue(session_maker):
    """Six active products across two categories, with distinct dates and prices."""
    seller = await create_user(session_maker, "s@example.com", (RoleName.SELLER,))
    tech = await make_category(session_maker, "Tech")
    home = await make_category(session_maker, "Home")

    async def add(title, category, price="10.00", days_ago=0, **kwargs):
        return await insert_product(
            session_maker,
            seller.id,
            category.id,
            title=title,
            price=price,
            created_at=NOW - timedelta(days=days_ago),
            **kwargs,
        )

    await add("Red Lamp", home, "30.00", 5, description="Warm reading light")
    await add("Blue Lamp", home, "20.00", 4)
    await add("Laptop Stand", tech, "45.50", 3, description="Aluminium, 100% sturdy")
    await add("Mouse_Pad", tech, "9.99", 2)
    await add(
        "Antique Clock",
        home,
        None,
        1,
        listing_type=ListingType.AUCTION,
        starting_price="100.00",
        auction_end_at=NOW + timedelta(days=2),
    )
    await add(
        "Old Radio",
        tech,
        None,
        0,
        listing_type=ListingType.AUCTION,
        starting_price="15.00",
        auction_end_at=NOW + timedelta(hours=5),
    )
    await add(
        "Ended Auction",
        tech,
        None,
        6,
        listing_type=ListingType.AUCTION,
        starting_price="1.00",
        auction_end_at=NOW - timedelta(hours=1),
    )


async def titles(client: AsyncClient, query: str = "") -> list[str]:
    response = await client.get(f"/api/products?{query}")
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["items"]]


async def test_search_matches_title_case_insensitively(client, catalogue) -> None:
    assert sorted(await titles(client, "search=LAMP")) == ["Blue Lamp", "Red Lamp"]


async def test_search_matches_description(client, catalogue) -> None:
    assert await titles(client, "search=reading light") == ["Red Lamp"]


async def test_search_treats_like_wildcards_literally(client, catalogue) -> None:
    assert await titles(client, "search=100%25") == ["Laptop Stand"]
    assert await titles(client, "search=_") == ["Mouse_Pad"]
    assert await titles(client, "search=%25") == ["Laptop Stand"]


async def test_search_is_safe_against_sql_injection(client, catalogue) -> None:
    assert await titles(client, "search=' OR 1=1; DROP TABLE products;--") == []
    assert len(await titles(client, "page_size=100")) == 7  # table intact


async def test_category_filter(client, catalogue) -> None:
    assert sorted(await titles(client, "category=home")) == [
        "Antique Clock",
        "Blue Lamp",
        "Red Lamp",
    ]
    assert await titles(client, "category=unknown") == []


async def test_listing_type_filter(client, catalogue) -> None:
    auctions = await titles(client, "listing_type=AUCTION")
    assert sorted(auctions) == ["Antique Clock", "Ended Auction", "Old Radio"]
    assert len(await titles(client, "listing_type=FIXED_PRICE")) == 4


async def test_price_filters_use_price_or_starting_price(client, catalogue) -> None:
    assert sorted(await titles(client, "min_price=20&max_price=45.50")) == [
        "Blue Lamp",
        "Laptop Stand",
        "Red Lamp",
    ]
    assert sorted(await titles(client, "max_price=15")) == [
        "Ended Auction",
        "Mouse_Pad",
        "Old Radio",
    ]
    assert await titles(client, "min_price=100") == ["Antique Clock"]


async def test_filters_combine(client, catalogue) -> None:
    assert await titles(client, "search=lamp&category=home&max_price=25") == [
        "Blue Lamp"
    ]


async def test_sort_modes(client, catalogue) -> None:
    newest = await titles(client)
    assert newest[0] == "Old Radio" and newest[-1] == "Ended Auction"
    assert await titles(client, "sort_by=oldest") == newest[::-1]
    low = await titles(client, "sort_by=price_low_to_high")
    assert low[:2] == ["Ended Auction", "Mouse_Pad"] and low[-1] == "Antique Clock"
    assert await titles(client, "sort_by=price_high_to_low") == low[::-1]
    assert await titles(client, "sort_by=newest&sort_order=asc") == newest[::-1]


async def test_ending_soon_lists_only_running_auctions_nearest_first(
    client, catalogue
) -> None:
    assert await titles(client, "sort_by=ending_soon") == ["Old Radio", "Antique Clock"]
    assert await titles(client, "sort_by=ending_soon&sort_order=desc") == [
        "Antique Clock",
        "Old Radio",
    ]


async def test_pagination_metadata_and_boundaries(client, catalogue) -> None:
    body = (await client.get("/api/products?page_size=3")).json()
    assert (body["total"], body["page"], body["page_size"], body["total_pages"]) == (
        7,
        1,
        3,
        3,
    )
    assert len(body["items"]) == 3
    last = (await client.get("/api/products?page_size=3&page=3")).json()
    assert len(last["items"]) == 1
    beyond = (await client.get("/api/products?page_size=3&page=4")).json()
    assert beyond["items"] == [] and beyond["total"] == 7 and beyond["total_pages"] == 3


async def test_pages_do_not_overlap_or_skip(client, catalogue) -> None:
    seen: list[str] = []
    for page in (1, 2, 3, 4):
        seen += await titles(client, f"page_size=2&page={page}")
    assert len(seen) == 7 and len(set(seen)) == 7


async def test_ordering_is_stable_when_sort_keys_tie(client, session_maker) -> None:
    seller = await create_user(session_maker, "s@example.com", (RoleName.SELLER,))
    category = await make_category(session_maker, "Tie")
    for index in range(6):  # identical price and creation time
        await insert_product(
            session_maker,
            seller.id,
            category.id,
            title=f"Same {index}",
            price="5.00",
            created_at=NOW,
        )
    first = await titles(client, "sort_by=price_low_to_high&page_size=100")
    assert first == await titles(client, "sort_by=price_low_to_high&page_size=100")
    paged: list[str] = []
    for page in (1, 2, 3):
        paged += await titles(
            client, f"sort_by=price_low_to_high&page_size=2&page={page}"
        )
    assert paged == first


async def test_empty_results(client, session_maker) -> None:
    body = (await client.get("/api/products?search=nothing")).json()
    assert body == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 12,
        "total_pages": 0,
    }


@pytest.mark.parametrize(
    "query",
    [
        "page=0",
        "page=-1",
        "page=abc",
        "page_size=0",
        "page_size=101",
        "min_price=-1",
        "min_price=abc",
        "min_price=10&max_price=5",
        "sort_by=random",
        "sort_order=sideways",
        "listing_type=BARTER",
        "search=",
        f"search={'x' * 101}",
        "unknown=1",
    ],
)
async def test_invalid_query_parameters_are_rejected(client, query) -> None:
    assert (await client.get(f"/api/products?{query}")).status_code == 422


async def test_list_items_expose_card_fields_only(client, catalogue) -> None:
    item = (await client.get("/api/products?search=Laptop")).json()["items"][0]
    assert set(item) == {
        "id",
        "title",
        "slug",
        "category",
        "listing_type",
        "price",
        "starting_price",
        "buy_now_price",
        "currency",
        "stock",
        "auction_end_at",
        "created_at",
        "primary_image_url",
    }
    assert item["category"]["slug"] == "tech" and item["primary_image_url"] is None
