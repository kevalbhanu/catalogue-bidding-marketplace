from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.db.session import get_db
from app.main import app


class FakeSession:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def execute(self, *_: object) -> None:
        if self.error:
            raise self.error


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_root_returns_200(client: TestClient) -> None:
    assert client.get("/").status_code == 200


def test_root_returns_running_status(client: TestClient) -> None:
    assert client.get("/").json() == {
        "message": "Catalogue Bidding Marketplace API",
        "status": "running",
    }


def test_health_reports_connected_database(client: TestClient) -> None:
    app.dependency_overrides[get_db] = lambda: FakeSession()
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "connected"}


def test_health_returns_503_when_database_fails(client: TestClient) -> None:
    failing = FakeSession(OperationalError("SELECT 1", {}, Exception("down")))
    app.dependency_overrides[get_db] = lambda: failing
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unhealthy"
    assert response.json()["database"] == "unavailable"
