"""Live Gemini smoke test. NOT part of the pytest suite (it needs a real key, network
access and spends a few provider calls).

    uv run python scripts/ai_live_smoke.py

Runs against the isolated *_test database (never the development database), ingests the
sample knowledge under a `live-smoke/` prefix, and deletes it again. Prints model names,
dimensions and results; never the API key.
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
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

from langchain_core.messages import HumanMessage
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.ai.errors import AIError
from app.ai.providers.gemini import GeminiChatProvider, GeminiEmbeddingProvider
from app.ai.rag.loaders import load_document
from app.core.config import get_settings
from app.models import KnowledgeDocument, KnowledgeStatus
from app.schemas.knowledge import KnowledgeMetadata
from app.services import knowledge_service, rag_service

SAMPLES = BACKEND / "app" / "ai" / "knowledge_samples"
QUESTION = "How much RAM and what SSD size should I get for programming?"


def step(label: str) -> None:
    print(f"\n== {label}")


async def main() -> int:
    settings = get_settings()
    chat, embedder = GeminiChatProvider(settings), GeminiEmbeddingProvider(settings)
    step("configuration (from environment settings)")
    print("chat provider/model     :", settings.llm_provider, "/", chat.model_name)
    print(
        "embedding provider/model:",
        settings.embedding_provider,
        "/",
        embedder.model_name,
    )
    print("configured dimensions   :", embedder.dimensions)
    print(
        "api key configured      :",
        bool(settings.gemini_api_key.get_secret_value().strip()),
    )
    print("database                :", name)

    step("1. real embedding")
    started = time.perf_counter()
    vector = await embedder.embed_query("laptop with 16 GB RAM")
    print(
        f"returned dimensions: {len(vector)} ({int((time.perf_counter() - started) * 1000)} ms)"
    )
    docs = await embedder.embed_documents(["first text", "second text"])
    print("batch:", len(docs), "vectors of", {len(v) for v in docs})

    step("2. real chat call")
    started = time.perf_counter()
    reply = await chat.generate([HumanMessage("Reply with the single word: pong")])
    print(
        f"reply: {reply.strip()[:60]!r} ({int((time.perf_counter() - started) * 1000)} ms)"
    )

    engine = create_async_engine(test_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    admin = SimpleNamespace(id=None)
    failures = 0
    try:
        async with sessions() as session:
            step("3. ingest sample knowledge (PUBLISHED, prefix live-smoke/)")
            for entry in json.loads(
                (SAMPLES / "manifest.json").read_text(encoding="utf-8")
            ):
                meta = KnowledgeMetadata(
                    **{k: v for k, v in entry.items() if k != "file"},
                    status=KnowledgeStatus.PUBLISHED,
                )
                meta.source = "live-smoke/" + meta.source.removeprefix("sample/")
                path = SAMPLES / entry["file"]
                document = load_document(path.read_bytes(), path.name, meta.source)
                action, stored, _ = await knowledge_service.ingest_document(
                    session,
                    embedder,
                    settings,
                    admin,
                    meta,
                    document,  # type: ignore[arg-type]
                )
                print(
                    f"{action:8} {meta.source}  chunks={stored.chunk_count}  model={stored.embedding_model}"
                )

            step("4. retrieval (BUYER)")
            hits = await knowledge_service.retrieve(
                session,
                embedder,
                settings,
                query=QUESTION,
                audience=entry_audience("BUYER"),
            )
            for h in hits:
                print(f"{h.score:.3f}  {h.source}  [{h.audience}]")
            seller = await knowledge_service.retrieve(
                session,
                embedder,
                settings,
                query=QUESTION,
                audience=entry_audience("SELLER"),
            )
            print(
                "seller results mixed with buyer docs:",
                any(h.audience != "SELLER" for h in seller),
            )

            step("5. grounded question answering")
            answer = await rag_service.answer_question(
                session,
                chat,
                embedder,
                settings,
                question=QUESTION,
                audience=entry_audience("BUYER"),
            )
            print("answer:", answer.answer)
            print("insufficient_context:", answer.insufficient_context)
            print("citations:", [(c.source, c.quote) for c in answer.citations])
            print("warnings:", answer.warnings)
            if not hits or not answer.citations or answer.insufficient_context:
                failures += 1
                print("!! expected a cited answer")

        step("6. provider failures are controlled errors")
        bad_key = settings.model_copy(
            update={"gemini_api_key": SecretStr("invalid-key")}
        )
        bad_model = settings.model_copy(update={"llm_model": "no-such-model-xyz"})
        no_key = settings.model_copy(update={"gemini_api_key": SecretStr("")})
        cases = {
            "invalid key (embedding)": lambda: GeminiEmbeddingProvider(
                bad_key
            ).embed_query("x"),
            "invalid key (chat)": lambda: GeminiChatProvider(bad_key).generate(
                [HumanMessage("hi")]
            ),
            "unknown chat model": lambda: GeminiChatProvider(bad_model).generate(
                [HumanMessage("hi")]
            ),
            "no key": lambda: GeminiChatProvider(no_key).generate([HumanMessage("hi")]),
        }
        for label, call in cases.items():
            try:
                await call()
                print(f"{label}: !! unexpectedly succeeded")
                failures += 1
            except AIError as error:
                leaked = settings.gemini_api_key.get_secret_value() in error.detail
                print(
                    f"{label}: {type(error).__name__} (HTTP {error.status_code}) detail={error.detail!r} leaks_key={leaked}"
                )
                failures += int(leaked)
            except Exception as error:  # noqa: BLE001 - uncontrolled error = defect
                print(f"{label}: !! UNCONTROLLED {type(error).__name__}")
                failures += 1
    finally:
        async with sessions() as session:
            await session.execute(
                delete(KnowledgeDocument).where(
                    KnowledgeDocument.source.like("live-smoke/%")
                )
            )
            await session.commit()
        await engine.dispose()
        print("\n(cleanup: live-smoke documents removed)")
    print("\nRESULT:", "OK" if not failures else f"{failures} problem(s)")
    return 1 if failures else 0


def entry_audience(value: str):
    from app.models import KnowledgeAudience

    return KnowledgeAudience(value)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
