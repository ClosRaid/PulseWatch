import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import url_safety
from app.core.exceptions import UrlResolutionError
from app.db.session import get_session
from app.main import app
from app.models import Base

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"
MONITORS_URL = "/api/v1/monitors"
PASSWORD = "correct-horse-battery"

FAKE_DNS = {
    "example.com": ["93.184.216.34"],
    "api.example.org": ["8.8.8.8", "2606:4700:4700::1111"],
    "internal.example.com": ["10.0.0.5"],
    "mixed.example.com": ["93.184.216.34", "192.168.0.10"],
}


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    async def resolve(hostname, port):
        try:
            return FAKE_DNS[hostname]
        except KeyError:
            raise UrlResolutionError("Host name could not be resolved") from None

    monkeypatch.setattr(url_safety, "_resolve", resolve)


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest_asyncio.fixture
async def client(session_factory):
    async def _get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


async def _auth_headers(client: AsyncClient, email: str) -> dict[str, str]:
    registered = await client.post(
        REGISTER_URL, json={"email": email, "password": PASSWORD}
    )
    assert registered.status_code == 201
    login = await client.post(LOGIN_URL, json={"email": email, "password": PASSWORD})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest_asyncio.fixture
async def alice(client):
    return await _auth_headers(client, "alice@example.com")


@pytest_asyncio.fixture
async def bob(client):
    return await _auth_headers(client, "bob@example.com")


def _payload(**overrides) -> dict:
    payload = {"name": "My site", "url": "https://example.com/health"}
    payload.update(overrides)
    return payload


async def _create(client, headers, **overrides) -> dict:
    response = await client.post(MONITORS_URL, json=_payload(**overrides), headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


# --- создание монитора -------------------------------------------------------


async def test_create_monitor_with_defaults(client, alice):
    me = (await client.get("/api/v1/auth/me", headers=alice)).json()

    response = await client.post(MONITORS_URL, json=_payload(), headers=alice)

    assert response.status_code == 201
    body = response.json()
    assert uuid.UUID(body["id"])
    assert body["user_id"] == me["id"]
    assert body["name"] == "My site"
    assert body["url"] == "https://example.com/health"
    assert body["interval_seconds"] == 300
    assert body["timeout_seconds"] == 10
    assert body["expected_status_code"] == 200
    assert body["is_active"] is True
    assert body["created_at"]
    assert body["updated_at"]


async def test_create_monitor_with_custom_values(client, alice):
    body = await _create(
        client,
        alice,
        name="  API  ",
        url="http://api.example.org:8080/v1/status",
        interval_seconds=60,
        timeout_seconds=30,
        expected_status_code=204,
        is_active=False,
    )

    assert body["name"] == "API"
    assert body["url"] == "http://api.example.org:8080/v1/status"
    assert body["interval_seconds"] == 60
    assert body["timeout_seconds"] == 30
    assert body["expected_status_code"] == 204
    assert body["is_active"] is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 101},
        {"url": "not-a-url"},
        {"url": "ftp://example.com/"},
        {"url": "file:///etc/passwd"},
        {"url": "https://user:secret@example.com/"},
        {"url": "https://example.com/" + "a" * 2100},
        {"interval_seconds": 59},
        {"interval_seconds": 0},
        {"interval_seconds": -60},
        {"interval_seconds": 86_401},
        {"timeout_seconds": 0},
        {"timeout_seconds": -5},
        {"timeout_seconds": 61},
        {"expected_status_code": 99},
        {"expected_status_code": 600},
        {"is_active": "maybe"},
        {"user_id": str(uuid.uuid4())},
    ],
)
async def test_create_rejects_invalid_payload(client, alice, overrides):
    response = await client.post(MONITORS_URL, json=_payload(**overrides), headers=alice)

    assert response.status_code == 422


async def test_create_rejects_missing_required_fields(client, alice):
    response = await client.post(MONITORS_URL, json={"name": "Only name"}, headers=alice)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://127.0.0.1:8000/",
        "http://10.0.0.1/",
        "http://192.168.1.10/",
        "http://172.16.5.5/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://0.0.0.0/",
        "http://postgres:5432/",
        "http://internal.example.com/",
        "http://mixed.example.com/",
    ],
)
async def test_create_blocks_internal_addresses(client, alice, url):
    response = await client.post(MONITORS_URL, json=_payload(url=url), headers=alice)

    assert response.status_code == 422
    assert (await client.get(MONITORS_URL, headers=alice)).json() == []


async def test_create_rejects_unresolvable_host(client, alice):
    response = await client.post(
        MONITORS_URL, json=_payload(url="https://unknown.example.com/"), headers=alice
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "url"]


# --- список и получение монитора --------------------------------------------


async def test_list_returns_only_own_monitors(client, alice, bob):
    own = [
        await _create(client, alice, name="A1"),
        await _create(client, alice, name="A2"),
    ]
    await _create(client, bob, name="B1")

    response = await client.get(MONITORS_URL, headers=alice)

    assert response.status_code == 200
    items = response.json()
    assert {item["id"] for item in items} == {monitor["id"] for monitor in own}
    created = [item["created_at"] for item in items]
    assert created == sorted(created, reverse=True)


async def test_list_is_empty_for_new_user(client, alice):
    response = await client.get(MONITORS_URL, headers=alice)

    assert response.status_code == 200
    assert response.json() == []


async def test_get_own_monitor(client, alice):
    monitor = await _create(client, alice)

    response = await client.get(f"{MONITORS_URL}/{monitor['id']}", headers=alice)

    assert response.status_code == 200
    assert response.json()["id"] == monitor["id"]


async def test_get_foreign_monitor_returns_404(client, alice, bob):
    monitor = await _create(client, alice)

    response = await client.get(f"{MONITORS_URL}/{monitor['id']}", headers=bob)

    assert response.status_code == 404


async def test_get_unknown_monitor_returns_404(client, alice):
    response = await client.get(f"{MONITORS_URL}/{uuid.uuid4()}", headers=alice)

    assert response.status_code == 404


async def test_get_with_invalid_id_returns_422(client, alice):
    response = await client.get(f"{MONITORS_URL}/not-a-uuid", headers=alice)

    assert response.status_code == 422


# --- изменение, включение и отключение --------------------------------------


async def test_patch_updates_only_given_fields(client, alice):
    monitor = await _create(client, alice, interval_seconds=120)

    response = await client.patch(
        f"{MONITORS_URL}/{monitor['id']}", json={"name": "Renamed"}, headers=alice
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Renamed"
    assert body["url"] == monitor["url"]
    assert body["interval_seconds"] == 120
    assert body["updated_at"] != monitor["updated_at"]


async def test_patch_updates_all_fields(client, alice):
    monitor = await _create(client, alice)

    response = await client.patch(
        f"{MONITORS_URL}/{monitor['id']}",
        json={
            "name": "New",
            "url": "https://api.example.org/ping",
            "interval_seconds": 600,
            "timeout_seconds": 20,
            "expected_status_code": 301,
            "is_active": False,
        },
        headers=alice,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "New"
    assert body["url"] == "https://api.example.org/ping"
    assert body["interval_seconds"] == 600
    assert body["timeout_seconds"] == 20
    assert body["expected_status_code"] == 301
    assert body["is_active"] is False


async def test_patch_disables_and_enables_monitor(client, alice):
    monitor = await _create(client, alice)
    url = f"{MONITORS_URL}/{monitor['id']}"

    disabled = await client.patch(url, json={"is_active": False}, headers=alice)
    assert disabled.status_code == 200
    assert disabled.json()["is_active"] is False
    assert (await client.get(url, headers=alice)).json()["is_active"] is False

    enabled = await client.patch(url, json={"is_active": True}, headers=alice)
    assert enabled.status_code == 200
    assert enabled.json()["is_active"] is True


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"name": None},
        {"url": None},
        {"is_active": None},
        {"name": "   "},
        {"interval_seconds": 30},
        {"timeout_seconds": 0},
        {"expected_status_code": 700},
        {"url": "http://localhost/"},
        {"url": "http://internal.example.com/"},
        {"url": "https://unknown.example.com/"},
        {"user_id": str(uuid.uuid4())},
    ],
)
async def test_patch_rejects_invalid_changes_and_keeps_monitor(client, alice, changes):
    monitor = await _create(client, alice)
    url = f"{MONITORS_URL}/{monitor['id']}"

    response = await client.patch(url, json=changes, headers=alice)

    assert response.status_code == 422
    unchanged = (await client.get(url, headers=alice)).json()
    assert unchanged["name"] == monitor["name"]
    assert unchanged["url"] == monitor["url"]
    assert unchanged["interval_seconds"] == monitor["interval_seconds"]
    assert unchanged["user_id"] == monitor["user_id"]


async def test_patch_foreign_monitor_returns_404_and_changes_nothing(client, alice, bob):
    monitor = await _create(client, alice)
    url = f"{MONITORS_URL}/{monitor['id']}"

    response = await client.patch(url, json={"name": "Hacked"}, headers=bob)

    assert response.status_code == 404
    assert (await client.get(url, headers=alice)).json()["name"] == monitor["name"]


async def test_patch_unknown_monitor_returns_404(client, alice):
    response = await client.patch(
        f"{MONITORS_URL}/{uuid.uuid4()}", json={"name": "x"}, headers=alice
    )

    assert response.status_code == 404


# --- удаление монитора -------------------------------------------------------


async def test_delete_own_monitor(client, alice):
    monitor = await _create(client, alice)
    url = f"{MONITORS_URL}/{monitor['id']}"

    response = await client.delete(url, headers=alice)

    assert response.status_code == 204
    assert response.content == b""
    assert (await client.get(url, headers=alice)).status_code == 404
    assert (await client.get(MONITORS_URL, headers=alice)).json() == []


async def test_delete_foreign_monitor_returns_404_and_keeps_it(client, alice, bob):
    monitor = await _create(client, alice)
    url = f"{MONITORS_URL}/{monitor['id']}"

    response = await client.delete(url, headers=bob)

    assert response.status_code == 404
    assert (await client.get(url, headers=alice)).status_code == 200


async def test_delete_unknown_monitor_returns_404(client, alice):
    response = await client.delete(f"{MONITORS_URL}/{uuid.uuid4()}", headers=alice)

    assert response.status_code == 404


# --- авторизация -------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", MONITORS_URL, _payload()),
        ("GET", MONITORS_URL, None),
        ("GET", f"{MONITORS_URL}/{uuid.uuid4()}", None),
        ("PATCH", f"{MONITORS_URL}/{uuid.uuid4()}", {"name": "x"}),
        ("DELETE", f"{MONITORS_URL}/{uuid.uuid4()}", None),
    ],
)
async def test_endpoints_require_authentication(client, method, path, body):
    response = await client.request(method, path, json=body)

    assert response.status_code == 401


async def test_endpoints_reject_invalid_token(client):
    response = await client.get(MONITORS_URL, headers={"Authorization": "Bearer bad.token"})

    assert response.status_code == 401


async def test_openapi_contains_monitor_endpoints(client):
    paths = (await client.get("/openapi.json")).json()["paths"]

    assert set(paths[MONITORS_URL]) == {"get", "post"}
    assert set(paths[f"{MONITORS_URL}/{{monitor_id}}"]) == {"get", "patch", "delete"}
