"""Migrations 0005 and 0006 downgrade cleanly (keeping pgvector and earlier tables) and
upgrades again. Runs only against the isolated *_test database."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import run_alembic

NEW = {
    "knowledge_documents",
    "knowledge_chunks",
    "conversation_threads",
    "conversation_messages",
    "user_ai_preferences",
}


async def tables(url: str) -> tuple[set[str], bool]:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as conn:
        names = {
            r[0]
            for r in await conn.execute(
                text("select tablename from pg_tables where schemaname='public'")
            )
        }
        ext = bool(
            await conn.scalar(text("select 1 from pg_extension where extname='vector'"))
        )
    await engine.dispose()
    return names, ext


async def test_0005_downgrade_and_reupgrade(migrated_database: str, engine) -> None:
    run_alembic("downgrade", "0004")
    try:
        names, ext = await tables(migrated_database)
        assert not NEW & names and ext and {"orders", "users"} <= names
    finally:
        run_alembic("upgrade", "head")
    names, _ = await tables(migrated_database)
    assert NEW <= names


async def test_0006_downgrade_and_reupgrade(migrated_database: str, engine) -> None:
    run_alembic("downgrade", "0005")
    try:
        names, _ = await tables(migrated_database)
        assert not {"agent_checkpoints", "agent_checkpoint_writes"} & names
        assert "conversation_threads" in names  # earlier AI tables stay
    finally:
        run_alembic("upgrade", "head")
    names, _ = await tables(migrated_database)
    assert {"agent_checkpoints", "agent_checkpoint_writes"} <= names
