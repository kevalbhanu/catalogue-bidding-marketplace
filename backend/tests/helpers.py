import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.cookies import SimpleCookie

from httpx import AsyncClient, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, hash_password
from app.models import (
    Auction,
    AuctionStatus,
    Category,
    ListingType,
    Product,
    ProductStatus,
    RoleName,
)
from app.repositories import user_repository as users

PASSWORD = "CorrectHorse-9"


async def create_user(
    session_maker: async_sessionmaker[AsyncSession],
    email: str = "user@example.com",
    roles: tuple[RoleName, ...] = (RoleName.BUYER,),
    *,
    is_active: bool = True,
    password: str = PASSWORD,
    full_name: str = "Test User",
):
    """Insert a user directly (trusted code path), bypassing the public API."""
    async with session_maker() as session:
        user = await users.create_user(
            session,
            email=email,
            full_name=full_name,
            hashed_password=hash_password(password),
        )
        user.is_active = is_active
        for role in roles:
            await users.assign_role(session, user.id, role)
        await session.commit()
        await session.refresh(user, attribute_names=["roles"])
        return user


async def login(
    client: AsyncClient, email: str = "user@example.com", password: str = PASSWORD
) -> Response:
    return await client.post(
        "/api/auth/login", json={"email": email, "password": password}
    )


def set_cookie_headers(response: Response) -> dict[str, str]:
    """Raw Set-Cookie header per cookie name, for asserting attributes."""
    parsed = {}
    for header in response.headers.get_list("set-cookie"):
        parsed[SimpleCookie(header).keys().__iter__().__next__()] = header
    return parsed


# ------------------------------------------------------------------ catalogue
async def sign_in(
    client: AsyncClient,
    session_maker: async_sessionmaker[AsyncSession],
    email: str,
    roles: tuple[RoleName, ...],
) -> dict[str, str]:
    """Create (if needed) and log in as `email`; returns the CSRF header for writes."""
    client.cookies.clear()
    try:
        await create_user(session_maker, email, roles)
    except IntegrityError:  # user already exists from an earlier sign_in
        pass
    assert (await login(client, email)).status_code == 200
    return {CSRF_HEADER_NAME: client.cookies[CSRF_COOKIE_NAME]}


async def make_category(
    session_maker: async_sessionmaker[AsyncSession],
    name: str = "Electronics",
    *,
    is_active: bool = True,
) -> Category:
    async with session_maker() as session:
        category = Category(
            name=name, slug=name.lower().replace(" ", "-"), is_active=is_active
        )
        session.add(category)
        await session.commit()
        return category


def product_payload(category_id: uuid.UUID, **overrides: object) -> dict:
    payload = {
        "title": "Vintage Camera",
        "description": "A well kept film camera.",
        "category_id": str(category_id),
        "listing_type": "FIXED_PRICE",
        "price": "99.50",
        "stock": 3,
    }
    return payload | overrides


def auction_payload(category_id: uuid.UUID, **overrides: object) -> dict:
    start = datetime.now(UTC) + timedelta(days=1)
    defaults = {
        "listing_type": "AUCTION",
        "price": None,
        "starting_price": "50.00",
        "auction_start_at": start.isoformat(),
        "auction_end_at": (start + timedelta(days=3)).isoformat(),
    }
    return product_payload(category_id, **(defaults | overrides))


async def insert_product(
    session_maker: async_sessionmaker[AsyncSession],
    seller_id: uuid.UUID,
    category_id: uuid.UUID,
    *,
    title: str = "Item",
    description: str = "Description",
    status: ProductStatus = ProductStatus.ACTIVE,
    listing_type: ListingType = ListingType.FIXED_PRICE,
    price: str | None = "10.00",
    starting_price: str | None = None,
    created_at: datetime | None = None,
    auction_end_at: datetime | None = None,
) -> Product:
    """Insert a product directly, bypassing the API (for search/sort fixtures)."""
    async with session_maker() as session:
        auction = listing_type is ListingType.AUCTION
        product = Product(
            seller_id=seller_id,
            category_id=category_id,
            title=title,
            slug=f"{title.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}",
            description=description,
            listing_type=listing_type,
            status=status,
            price=Decimal(price) if price else None,
            starting_price=Decimal(starting_price) if starting_price else None,
            stock=1,
            auction_start_at=(
                (auction_end_at or datetime.now(UTC)) - timedelta(days=1)
                if auction
                else None
            ),
            auction_end_at=auction_end_at if auction else None,
        )
        if created_at:
            product.created_at = created_at
        session.add(product)
        await session.commit()
        return product


# -------------------------------------------------------------------- auctions
async def make_auction(
    session_maker: async_sessionmaker[AsyncSession],
    seller_id: uuid.UUID,
    category_id: uuid.UUID,
    *,
    title: str = "Auction item",
    starting: str = "100.00",
    reserve: str | None = None,
    buy_now: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    status: ProductStatus = ProductStatus.ACTIVE,
) -> uuid.UUID:
    """Insert an auction product plus its auction row; live for the next hour by default."""
    now = datetime.now(UTC)
    start = start or now - timedelta(hours=1)
    end = end or now + timedelta(hours=1)
    async with session_maker() as session:
        product = Product(
            seller_id=seller_id,
            category_id=category_id,
            title=title,
            slug=f"{title.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}",
            description="Description",
            listing_type=ListingType.AUCTION,
            status=status,
            starting_price=Decimal(starting),
            reserve_price=Decimal(reserve) if reserve else None,
            buy_now_price=Decimal(buy_now) if buy_now else None,
            stock=1,
            auction_start_at=start,
            auction_end_at=end,
        )
        session.add(product)
        await session.flush()
        stored = (
            AuctionStatus.SCHEDULED
            if now < start
            else AuctionStatus.LIVE
            if now < end
            else AuctionStatus.ENDED
        )
        session.add(
            Auction(
                product_id=product.id, status=stored, current_price=Decimal(starting)
            )
        )
        await session.commit()
        return product.id


# ---------------------------------------------------------------------- orders
async def make_fixed(
    session_maker: async_sessionmaker[AsyncSession],
    seller_id: uuid.UUID,
    category_id: uuid.UUID,
    *,
    title: str = "Lamp",
    price: str = "100.00",
    stock: int = 5,
    status: ProductStatus = ProductStatus.ACTIVE,
) -> uuid.UUID:
    """Insert an ACTIVE fixed-price product with a chosen price and stock."""
    async with session_maker() as session:
        product = Product(
            seller_id=seller_id,
            category_id=category_id,
            title=title,
            slug=f"{title.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}",
            description="Description",
            listing_type=ListingType.FIXED_PRICE,
            status=status,
            price=Decimal(price),
            stock=stock,
        )
        session.add(product)
        await session.commit()
        return product.id


async def set_product(
    session_maker: async_sessionmaker[AsyncSession], product_id: uuid.UUID, **values
) -> None:
    async with session_maker() as session:
        product = await session.get(Product, product_id)
        for key, value in values.items():
            setattr(product, key, value)
        await session.commit()


async def stock_of(
    session_maker: async_sessionmaker[AsyncSession], product_id: uuid.UUID
) -> int:
    async with session_maker() as session:
        product = await session.get(Product, product_id)
        await session.refresh(product)
        return product.stock
