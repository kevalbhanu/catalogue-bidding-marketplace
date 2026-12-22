"""Load the sample knowledge into the database as PUBLISHED documents.

    uv run python -m app.ai.seed_knowledge

Needs an admin user (the first ADMIN found becomes `created_by`) and a configured
embedding provider (GEMINI_API_KEY). Safe to re-run: unchanged documents are skipped.
"""

import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.ai.providers import get_embedding_provider
from app.ai.rag.loaders import load_document
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import KnowledgeStatus, Role, User
from app.schemas.knowledge import KnowledgeMetadata
from app.services import knowledge_service

SAMPLES = Path(__file__).parent / "knowledge_samples"


async def main() -> None:
    settings, embedder = get_settings(), get_embedding_provider()
    async with SessionLocal() as session:
        admin = await session.scalar(
            select(User).join(User.roles).where(Role.name == "ADMIN").limit(1)
        )
        if admin is None:
            raise SystemExit("No ADMIN user exists; create one first.")
        for entry in json.loads(
            (SAMPLES / "manifest.json").read_text(encoding="utf-8")
        ):
            meta = KnowledgeMetadata(
                **{k: v for k, v in entry.items() if k != "file"},
                status=KnowledgeStatus.PUBLISHED,
            )
            path = SAMPLES / entry["file"]
            document = load_document(path.read_bytes(), path.name, meta.source)
            action, _, _ = await knowledge_service.ingest_document(
                session, embedder, settings, admin, meta, document
            )
            print(f"{action:17} {meta.source}")


if __name__ == "__main__":
    asyncio.run(main())
