import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import pytest
from dotenv import dotenv_values
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
_ROOT_ENV = dotenv_values(BACKEND_DIR.parent / ".env")
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or _ROOT_ENV.get(
    "TEST_DATABASE_URL"
)
_DEV_DATABASE_URL = _ROOT_ENV.get("DATABASE_URL")


def _database_name(url: str | None) -> str:
    return urlparse(url or "").path.lstrip("/")


def assert_safe_test_database() -> str:
    """Refuse to run unless the URL clearly targets a dedicated *_test database."""
    name = _database_name(TEST_DATABASE_URL)
    if not TEST_DATABASE_URL or not name.endswith("_test"):
        pytest.exit(
            "TEST_DATABASE_URL must be set and name a database ending in '_test'", 2
        )
    if name == _database_name(_DEV_DATABASE_URL):
        pytest.exit(
            "TEST_DATABASE_URL must differ from the development DATABASE_URL", 2
        )
    return TEST_DATABASE_URL


# The app's own settings must never see the development database or real secret.
os.environ["DATABASE_URL"] = (
    TEST_DATABASE_URL or "postgresql+asyncpg://test:test@localhost:5432/unset_test"
)
os.environ["JWT_SECRET_KEY"] = "test-only-secret-key-0123456789-abcdefghij"
os.environ["JWT_ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"
os.environ["COOKIE_SECURE"] = "false"
os.environ["COOKIE_SAMESITE"] = "lax"
os.environ.pop("COOKIE_DOMAIN", None)
# Tests never reach a real AI provider: no key, default models, fast retries.
os.environ["GEMINI_API_KEY"] = ""
os.environ["LLM_MODEL"] = ""
os.environ["EMBEDDING_MODEL"] = ""
os.environ["AI_RETRY_BASE_DELAY_SECONDS"] = "0"
# Uploads go to a throwaway directory, never the real backend/uploads folder.
_UPLOAD_DIR = tempfile.mkdtemp(prefix="marketplace-test-uploads-")
os.environ["UPLOAD_DIR"] = _UPLOAD_DIR
os.environ["MAX_UPLOAD_BYTES"] = str(1024 * 1024)
os.environ["MAX_IMAGES_PER_PRODUCT"] = "3"
atexit.register(shutil.rmtree, _UPLOAD_DIR, ignore_errors=True)


def run_alembic(*args: str) -> None:
    assert_safe_test_database()
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="session")
def migrated_database() -> str:
    url = assert_safe_test_database()
    run_alembic("upgrade", "head")
    return url


async def _truncate_users(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE users, categories CASCADE")
        )  # roles are kept; cascades to products and images


@pytest.fixture
async def engine(migrated_database: str) -> AsyncIterator[AsyncEngine]:
    test_engine = create_async_engine(migrated_database, poolclass=NullPool)
    await _truncate_users(test_engine)
    yield test_engine
    await _truncate_users(test_engine)
    await test_engine.dispose()


@pytest.fixture
def session_maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def client(
    session_maker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    # Imported here so the environment above is in place before settings load.
    from app.db.session import get_db
    from app.main import app

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as http_client:
        yield http_client
    app.dependency_overrides.clear()
