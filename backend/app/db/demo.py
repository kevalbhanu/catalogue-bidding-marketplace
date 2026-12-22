"""Demo catalogue data and small developer commands.

    uv run python -m app.db.demo seed                  # categories + 33 demo products
    uv run python -m app.db.demo reset                 # delete ONLY the demo products
    uv run python -m app.db.demo grant-role EMAIL ROLE # give an existing user a role

Everything is idempotent. Demo products belong to one inactive "Demo Seller" account
whose password is random and discarded, so nobody can log in as it. `reset` removes
only products owned by that account; real users and their products are never touched.
"""

import argparse
import asyncio
import secrets
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.core.slug import slugify
from app.db.seed import seed_roles
from app.db.session import SessionLocal
from app.models import (
    Category,
    ListingType,
    Product,
    ProductStatus,
    RoleName,
    User,
)
from app.repositories import user_repository as users

DEMO_SELLER_EMAIL = "demo-seller@marketplace.invalid"
_NAMESPACE = uuid.UUID("6f1c3a52-9d0e-4e5a-8d0a-0c1d2e3f4a5b")  # fixed: ids are stable

CATEGORIES = {
    "Electronics": "Phones, audio, cameras and computer accessories",
    "Home & Garden": "Furniture, lighting, tools and outdoor living",
    "Fashion": "Clothing, watches, bags and accessories",
    "Collectibles": "Vintage, antique and limited-edition items",
    "Sports & Outdoors": "Fitness, cycling, camping and team sports",
}

# (category, title, description, price | None, starting_price | None, hours_left | None, specs)
# A starting price + hours_left makes an auction ending that many hours after seeding.
_P = list[tuple[str, str, str, str | None, str | None, int | None, dict[str, str]]]
PRODUCTS: _P = [
    (
        "Electronics",
        "Noise-Cancelling Wireless Headphones",
        "Over-ear Bluetooth headphones with 30 hour battery life and active noise cancelling.",
        "189.00",
        None,
        None,
        {"Battery": "30 h", "Connectivity": "Bluetooth 5.3"},
    ),
    (
        "Electronics",
        "Mechanical Keyboard 75%",
        "Hot-swappable 75% keyboard with tactile switches and PBT keycaps.",
        "109.90",
        None,
        None,
        {"Layout": "75%", "Switches": "Tactile"},
    ),
    (
        "Electronics",
        "4K Action Camera",
        "Waterproof 4K camera with image stabilisation and a mounting kit.",
        "219.00",
        None,
        None,
        {"Resolution": "4K/60", "Waterproof": "10 m"},
    ),
    (
        "Electronics",
        "USB-C Docking Station",
        "Eight-port dock: dual HDMI, Ethernet, SD reader and 100 W pass-through charging.",
        "84.50",
        None,
        None,
        {"Ports": "8", "Power": "100 W"},
    ),
    (
        "Electronics",
        "Refurbished Tablet 10-inch",
        "Grade A refurbished tablet, 128 GB storage, 12 month warranty.",
        None,
        "120.00",
        30,
        {"Storage": "128 GB", "Grade": "A"},
    ),
    (
        "Electronics",
        "Retro Handheld Console",
        "Pre-owned handheld console with charger and three cartridges.",
        None,
        "35.00",
        70,
        {"Condition": "Used - good"},
    ),
    (
        "Electronics",
        "Portable Bluetooth Speaker",
        "Rugged waterproof speaker with 20 hours of playtime.",
        "59.00",
        None,
        None,
        {"Playtime": "20 h", "Rating": "IP67"},
    ),
    (
        "Home & Garden",
        "Solid Oak Bookshelf",
        "Five-shelf oak bookshelf, 180 cm tall, assembled and ready to use.",
        "329.00",
        None,
        None,
        {"Material": "Oak", "Height": "180 cm"},
    ),
    (
        "Home & Garden",
        "Cordless Drill Set",
        "18 V brushless drill with two batteries, charger and 40-piece bit set.",
        "129.00",
        None,
        None,
        {"Voltage": "18 V", "Batteries": "2"},
    ),
    (
        "Home & Garden",
        "Ceramic Plant Pots (Set of 3)",
        "Matt glazed pots with drainage holes and bamboo saucers.",
        "34.90",
        None,
        None,
        {"Pieces": "3"},
    ),
    (
        "Home & Garden",
        "Linen Duvet Cover Double",
        "Stonewashed European linen duvet cover with two pillowcases.",
        "92.00",
        None,
        None,
        {"Size": "Double", "Material": "Linen"},
    ),
    (
        "Home & Garden",
        "Mid-Century Armchair",
        "Restored 1960s armchair reupholstered in olive wool.",
        None,
        "240.00",
        52,
        {"Era": "1960s", "Fabric": "Wool"},
    ),
    (
        "Home & Garden",
        "Smart LED Floor Lamp",
        "Dimmable floor lamp with app control and warm-to-cool white light.",
        "74.00",
        None,
        None,
        {"Height": "160 cm"},
    ),
    (
        "Home & Garden",
        "Garden Tool Trio",
        "Hand trowel, pruner and cultivator with ash-wood handles.",
        "27.50",
        None,
        None,
        {"Pieces": "3"},
    ),
    (
        "Fashion",
        "Leather Weekender Bag",
        "Full-grain leather holdall with brass hardware and a shoulder strap.",
        "249.00",
        None,
        None,
        {"Material": "Leather", "Capacity": "38 L"},
    ),
    (
        "Fashion",
        "Automatic Dress Watch",
        "Stainless steel automatic watch with sapphire glass and a leather strap.",
        "399.00",
        None,
        None,
        {"Movement": "Automatic", "Case": "40 mm"},
    ),
    (
        "Fashion",
        "Merino Wool Sweater",
        "Crew-neck sweater in fine merino wool, available in navy.",
        "79.00",
        None,
        None,
        {"Material": "Merino wool"},
    ),
    (
        "Fashion",
        "Vintage Denim Jacket",
        "1990s oversized denim jacket in excellent condition.",
        None,
        "45.00",
        20,
        {"Era": "1990s", "Size": "L"},
    ),
    (
        "Fashion",
        "Silk Scarf Hand-Rolled",
        "Printed twill silk scarf, 90 x 90 cm, hand-rolled edges.",
        "58.00",
        None,
        None,
        {"Size": "90 x 90 cm"},
    ),
    (
        "Fashion",
        "Waterproof Hiking Boots",
        "Leather boots with a breathable membrane and grippy outsole.",
        "145.00",
        None,
        None,
        {"Material": "Leather", "Waterproof": "Yes"},
    ),
    (
        "Collectibles",
        "First-Edition Sci-Fi Paperback",
        "1968 first-edition paperback with light shelf wear.",
        None,
        "60.00",
        100,
        {"Year": "1968", "Edition": "First"},
    ),
    (
        "Collectibles",
        "Antique Brass Telescope",
        "Victorian brass telescope with leather grip, fully functional.",
        None,
        "180.00",
        140,
        {"Era": "Victorian"},
    ),
    (
        "Collectibles",
        "Vinyl Record Collection (20 LPs)",
        "Twenty classic rock LPs, all graded VG+ or better.",
        "210.00",
        None,
        None,
        {"Count": "20", "Grade": "VG+"},
    ),
    (
        "Collectibles",
        "Limited Edition Enamel Pin Set",
        "Numbered set of six enamel pins in a collector tin.",
        "42.00",
        None,
        None,
        {"Numbered": "Yes"},
    ),
    (
        "Collectibles",
        "1950s Pocket Radio",
        "Working transistor pocket radio with its original leather case.",
        None,
        "75.00",
        8,
        {"Decade": "1950s"},
    ),
    (
        "Collectibles",
        "Signed Match-Day Football Print",
        "Framed print signed by the squad, with certificate of authenticity.",
        "135.00",
        None,
        None,
        {"Framed": "Yes"},
    ),
    (
        "Sports & Outdoors",
        "Carbon Road Bike Helmet",
        "Lightweight ventilated helmet with MIPS protection.",
        "119.00",
        None,
        None,
        {"Weight": "230 g"},
    ),
    (
        "Sports & Outdoors",
        "Two-Person Backpacking Tent",
        "Three-season freestanding tent weighing 1.6 kg.",
        "259.00",
        None,
        None,
        {"Capacity": "2", "Weight": "1.6 kg"},
    ),
    (
        "Sports & Outdoors",
        "Adjustable Dumbbell Pair",
        "Pair of dumbbells adjustable from 2 to 24 kg each.",
        "189.00",
        None,
        None,
        {"Range": "2-24 kg"},
    ),
    (
        "Sports & Outdoors",
        "Yoga Mat Natural Rubber",
        "Non-slip 5 mm natural rubber mat with a carry strap.",
        "49.00",
        None,
        None,
        {"Thickness": "5 mm"},
    ),
    (
        "Sports & Outdoors",
        "Used Gravel Bike 56 cm",
        "Aluminium gravel bike, 1x11 gearing, serviced and ready to ride.",
        None,
        "520.00",
        90,
        {"Frame": "56 cm"},
    ),
    (
        "Sports & Outdoors",
        "Insulated Steel Water Bottle",
        "750 ml double-wall bottle keeping drinks cold for 24 hours.",
        "24.00",
        None,
        None,
        {"Capacity": "750 ml"},
    ),
    (
        "Sports & Outdoors",
        "Trail Running Vest",
        "12 L running vest with two soft flasks and a whistle.",
        "89.00",
        None,
        None,
        {"Capacity": "12 L"},
    ),
]


async def seed_categories(session: AsyncSession) -> dict[str, uuid.UUID]:
    await session.execute(
        insert(Category)
        .values(
            [
                {
                    "id": uuid.uuid5(_NAMESPACE, name),
                    "name": name,
                    "slug": slugify(name),
                    "description": text,
                }
                for name, text in CATEGORIES.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=["name"])
    )
    await session.commit()
    rows = await session.execute(select(Category.name, Category.id))
    return {name: category_id for name, category_id in rows}


async def _demo_seller(session: AsyncSession) -> User:
    seller = await users.get_by_email(session, DEMO_SELLER_EMAIL)
    if seller is None:
        seller = await users.create_user(
            session,
            email=DEMO_SELLER_EMAIL,
            full_name="Demo Seller",
            hashed_password=hash_password(secrets.token_urlsafe(32)),  # never stored
        )
        seller.is_active = False  # cannot log in
        await users.assign_role(session, seller.id, RoleName.SELLER)
    return seller


async def seed_demo_products(session: AsyncSession) -> int:
    """Insert missing demo products; returns how many were created."""
    await seed_roles(session)
    category_ids = await seed_categories(session)
    seller = await _demo_seller(session)
    now = datetime.now(UTC)
    created = 0
    for category, title, description, price, starting, hours, specs in PRODUCTS:
        product_id = uuid.uuid5(_NAMESPACE, title)
        if await session.get(Product, product_id):
            continue
        auction = starting is not None
        session.add(
            Product(
                id=product_id,
                seller_id=seller.id,
                category_id=category_ids[category],
                title=title,
                slug=f"{slugify(title)}-{product_id.hex[:8]}",
                description=description,
                specifications=specs,
                listing_type=ListingType.AUCTION
                if auction
                else ListingType.FIXED_PRICE,
                status=ProductStatus.ACTIVE,
                price=Decimal(price) if price else None,
                starting_price=Decimal(starting) if starting else None,
                stock=1 if auction else 5,
                auction_start_at=now - timedelta(hours=6) if auction else None,
                auction_end_at=now + timedelta(hours=hours)
                if auction and hours
                else None,
            )
        )
        created += 1
    await session.commit()
    return created


async def reset_demo_products(session: AsyncSession) -> int:
    seller = await users.get_by_email(session, DEMO_SELLER_EMAIL)
    if seller is None:
        return 0
    result = await session.execute(
        delete(Product).where(Product.seller_id == seller.id)
    )
    await session.commit()
    return result.rowcount or 0


async def grant_role(session: AsyncSession, email: str, role: str) -> None:
    user = await users.get_by_email(session, email.strip().lower())
    if user is None:
        raise SystemExit(f"No user with email {email}")
    await users.assign_role(session, user.id, RoleName(role.upper()))
    await session.commit()


async def _main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed")
    commands.add_parser("reset")
    grant = commands.add_parser("grant-role")
    grant.add_argument("email")
    grant.add_argument("role", choices=[r.value for r in RoleName])
    args = parser.parse_args(argv)
    async with SessionLocal() as session:
        if args.command == "seed":
            print(f"Created {await seed_demo_products(session)} demo products")
        elif args.command == "reset":
            print(f"Deleted {await reset_demo_products(session)} demo products")
        else:
            await grant_role(session, args.email, args.role)
            print(f"{args.email} now has role {args.role}")


if __name__ == "__main__":
    asyncio.run(_main(sys.argv[1:]))
