"""Live smoke test of the Search and Listing agents. NOT part of the pytest suite (it
needs a real Gemini key and spends a few provider calls).

    uv run python scripts/agents_live_smoke.py

Runs against the isolated *_test database: creates a temporary buyer, seller, category
and products, ingests the sample knowledge, drives both agents through the service layer
(including a follow-up turn) and removes everything again. Never prints the API key.
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
root_env = dotenv_values(BACKEND.parent / ".env")
test_url = os.environ.get("TEST_DATABASE_URL") or root_env.get("TEST_DATABASE_URL")
dev_url = root_env.get("DATABASE_URL")
name = urlparse(test_url or "").path.lstrip("/")
if not name.endswith("_test") or name == urlparse(dev_url or "").path.lstrip("/"):
    sys.exit("TEST_DATABASE_URL must name an isolated *_test database")
os.environ["DATABASE_URL"] = test_url  # before the app settings load
sys.path.insert(0, str(BACKEND))

from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.ai.graph.checkpointer import PostgresCheckpointSaver
from app.ai.providers.gemini import GeminiChatProvider, GeminiEmbeddingProvider
from app.ai.rag.loaders import load_document
from app.ai.schemas.agents import ListingChatRequest
from app.core.config import get_settings
from app.core.security import hash_password
from app.models import (
    Category,
    KnowledgeDocument,
    KnowledgeStatus,
    ListingType,
    Product,
    ProductStatus,
    RoleName,
    User,
)
from app.repositories import user_repository as users
from app.schemas.knowledge import KnowledgeMetadata
from app.services import agent_service, knowledge_service

SAMPLES = BACKEND / "app" / "ai" / "knowledge_samples"
TAG = "agents-live-smoke"


async def main() -> int:
    settings = get_settings()
    chat, embedder = GeminiChatProvider(settings), GeminiEmbeddingProvider(settings)
    engine = create_async_engine(test_url, poolclass=NullPool)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    saver = PostgresCheckpointSaver(sm)
    print("chat model:", chat.model_name, "| embedding model:", embedder.model_name)
    try:
        async with sm() as s:
            category = Category(
                name=f"{TAG} Laptops", slug=f"{TAG}-laptops", is_active=True
            )
            s.add(category)
            await s.flush()
            made = {}
            for role, label in ((RoleName.BUYER, "buyer"), (RoleName.SELLER, "seller")):
                user = await users.create_user(
                    s,
                    email=f"{TAG}-{label}@example.com",
                    full_name=f"Smoke {label}",
                    hashed_password=hash_password("Unused-Password-1"),
                )
                await users.assign_role(s, user.id, role)
                made[label] = user
            for title, price, stock in (
                ("Smoke Dell Latitude 16 GB RAM 512 GB SSD", "45000.00", 2),
                ("Smoke HP ProBook 8 GB RAM 256 GB SSD", "30000.00", 5),
            ):
                s.add(
                    Product(
                        seller_id=made["seller"].id,
                        category_id=category.id,
                        title=title,
                        slug=f"{TAG}-{title.lower().replace(' ', '-')}",
                        description="Business laptop.",
                        listing_type=ListingType.FIXED_PRICE,
                        status=ProductStatus.ACTIVE,
                        price=Decimal(price),
                        stock=stock,
                    )
                )
            await s.commit()
            buyer = await users.get_by_email(s, f"{TAG}-buyer@example.com")
            seller = await users.get_by_email(s, f"{TAG}-seller@example.com")
        for entry in json.loads(
            (SAMPLES / "manifest.json").read_text(encoding="utf-8")
        ):
            meta = KnowledgeMetadata(
                **{k: v for k, v in entry.items() if k != "file"},
                status=KnowledgeStatus.PUBLISHED,
            )
            meta.source = f"{TAG}/" + meta.source.removeprefix("sample/")
            path = SAMPLES / entry["file"]
            document = load_document(path.read_bytes(), path.name, meta.source)
            async with sm() as s:
                await knowledge_service.ingest_document(
                    s,
                    embedder,
                    settings,
                    SimpleNamespace(id=None),
                    meta,
                    document,  # type: ignore[arg-type]
                )

        print("\n== Search Agent")
        thread = None
        for text in (
            "Show me laptops under 40000 rupees",
            "Which of them is better for programming, and why?",
        ):
            async with sm() as s:
                reply = await agent_service.chat_search(
                    s, buyer, settings, chat, embedder, saver, text, thread
                )
            thread = reply.thread_id
            print(f"> {text}\n[{reply.intent}] {reply.message}")
            for p in reply.products:
                print(f"   - {p.title}: {p.currency} {p.price}, stock {p.stock}")
            print(
                "   sources:",
                [x.title for x in reply.sources],
                "warnings:",
                reply.warnings,
            )

        print("\n== Listing Agent")
        thread = None
        for text in (
            f"I want to sell a Lenovo ThinkPad T14 with 16 GB RAM in {TAG} Laptops, fixed price Rs 38000.",
            "I have 3 units. Please write the description.",
        ):
            async with sm() as s:
                reply = await agent_service.chat_listing(
                    s,
                    seller,
                    settings,
                    chat,
                    embedder,
                    saver,
                    ListingChatRequest(message=text, thread_id=thread),
                )
            thread = reply.thread_id
            print(
                f"> {text}\n[{reply.intent}] ready={reply.ready} missing={reply.missing} errors={reply.errors}"
            )
            print(
                "   draft:",
                reply.draft.model_dump(exclude_none=True, exclude={"specifications"}),
            )
            print("   warnings:", reply.warnings)
        return 0
    finally:
        async with sm() as s:
            await s.execute(
                delete(KnowledgeDocument).where(
                    KnowledgeDocument.source.like(f"{TAG}/%")
                )
            )
            await s.execute(delete(Product).where(Product.slug.like(f"{TAG}-%")))
            await s.execute(delete(User).where(User.email.like(f"{TAG}-%@example.com")))
            await s.execute(delete(Category).where(Category.slug.like(f"{TAG}-%")))
            await s.commit()
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
