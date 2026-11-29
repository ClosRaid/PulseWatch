from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient

from app.db.session import get_session
from app.main import app


def _override_session(execute: AsyncMock):
    async def _session():
        session = MagicMock()
        session.execute = execute
        yield session

    return _session


def test_health_returns_ok_when_database_is_reachable():
    app.dependency_overrides[get_session] = _override_session(AsyncMock())
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "up"}


def test_health_returns_degraded_when_database_is_unavailable():
    app.dependency_overrides[get_session] = _override_session(
        AsyncMock(side_effect=ConnectionError("database unavailable"))
    )
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "down"}


def test_openapi_contains_health_endpoint():
    app.dependency_overrides.clear()
    with TestClient(app) as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    assert "/api/v1/health" in response.json()["paths"]
