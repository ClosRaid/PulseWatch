import asyncio
import logging
import ssl
import uuid

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.deps import get_http_checker
from app.core import url_safety
from app.core.exceptions import UrlResolutionError
from app.core.logging import configure_logging
from app.db.session import get_session
from app.main import app
from app.models import Base, MonitorCheck
from app.models.monitor_check import CheckStatus
from app.services.http_checker import MAX_REDIRECTS, MAX_RESPONSE_BYTES, HttpChecker

REGISTER_URL = "/api/v1/auth/register"
LOGIN_URL = "/api/v1/auth/login"
MONITORS_URL = "/api/v1/monitors"
PASSWORD = "correct-horse-battery"

URL = "https://example.com/health"
SECRET = "s3cr3t-token"

FAKE_DNS = {
    "example.com": ["93.184.216.34"],
    "api.example.org": ["8.8.8.8", "2606:4700:4700::1111"],
    "other.example.org": ["1.1.1.1"],
    "internal.example.com": ["10.0.0.5"],
}


# --- тестовые объекты --------------------------------------------------------


class _Stream(httpx.AsyncByteStream):
    """Response body that is streamed, so it is read the way a real one is."""

    def __init__(self, *chunks: bytes) -> None:
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class _EndlessStream(_Stream):
    CHUNK = 16 * 1024

    def __init__(self) -> None:
        super().__init__()
        self.sent = 0

    async def __aiter__(self):
        while True:
            self.sent += self.CHUNK
            yield b"x" * self.CHUNK
            await asyncio.sleep(0)


def _response(status_code: int = 200, *, location: str | None = None, stream=None):
    headers = {"Location": location} if location else {}
    return httpx.Response(status_code, headers=headers, stream=stream or _Stream())


def _raising(exc: Exception):
    def handler(request: httpx.Request):
        raise exc

    return handler


class _Upstream:
    """Fake remote server: records requests and answers with ``handler``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler = lambda request: _response(200)

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        return self.handler(request)


# --- фикстуры ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    table = {host: list(addresses) for host, addresses in FAKE_DNS.items()}

    async def resolve(hostname, port):
        try:
            return table[hostname]
        except KeyError:
            raise UrlResolutionError("Host name could not be resolved") from None

    monkeypatch.setattr(url_safety, "_resolve", resolve)
    return table


@pytest.fixture
def upstream():
    return _Upstream()


@pytest_asyncio.fixture
async def checker(upstream):
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
        yield HttpChecker(http)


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
async def client(session_factory, checker):
    async def _get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _get_session
    app.dependency_overrides[get_http_checker] = lambda: checker
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


async def _auth_headers(client: httpx.AsyncClient, email: str) -> dict[str, str]:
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


async def _create_monitor(client, headers, **overrides) -> dict:
    payload = {"name": "My site", "url": URL}
    payload.update(overrides)
    response = await client.post(MONITORS_URL, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def _stored_checks(session_factory) -> list[MonitorCheck]:
    async with session_factory() as session:
        result = await session.execute(select(MonitorCheck))
        return list(result.scalars().all())


async def _check(checker, url=URL, timeout=5, expected=200):
    return await checker.check(
        url=url, timeout_seconds=timeout, expected_status_code=expected
    )


# --- проверка: статус --------------------------------------------------------


async def test_up_when_status_matches_expected(checker):
    result = await _check(checker)

    assert result.status == CheckStatus.UP
    assert result.http_status_code == 200
    assert result.error_message is None
    assert result.response_time_ms is not None
    assert result.response_time_ms >= 0
    assert result.checked_at.tzinfo is not None


async def test_up_when_custom_expected_status_matches(checker, upstream):
    upstream.handler = lambda request: _response(204)

    result = await _check(checker, expected=204)

    assert result.status == CheckStatus.UP
    assert result.http_status_code == 204


@pytest.mark.parametrize("status_code", [401, 404, 500, 503])
async def test_down_on_http_error_status(checker, upstream, status_code):
    upstream.handler = lambda request: _response(status_code)

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.http_status_code == status_code
    assert result.error_message == (
        f"Unexpected status code {status_code}, expected 200"
    )
    assert result.response_time_ms is not None


async def test_response_time_is_measured(checker, upstream):
    async def slow(request):
        await asyncio.sleep(0.1)
        return _response(200)

    upstream.handler = slow

    result = await _check(checker)

    assert result.status == CheckStatus.UP
    assert result.response_time_ms >= 90


# --- проверка: ошибки --------------------------------------------------------


@pytest.mark.parametrize(
    "exc",
    [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.PoolTimeout("t")],
)
async def test_down_on_httpx_timeout(checker, upstream, exc):
    upstream.handler = _raising(exc)

    result = await _check(checker, timeout=7)

    assert result.status == CheckStatus.DOWN
    assert result.http_status_code is None
    assert result.response_time_ms is None
    assert result.error_message == "Request timed out after 7s"


async def test_timeout_is_a_deadline_for_the_whole_check(checker, upstream):
    async def hang(request):
        await asyncio.sleep(5)
        return _response(200)

    upstream.handler = hang

    result = await _check(checker, timeout=0.05)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Request timed out after 0.05s"


async def test_down_on_dns_failure(checker, upstream):
    result = await _check(checker, url="https://unknown.example.com/")

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "DNS resolution failed"
    assert result.http_status_code is None
    assert upstream.requests == []


async def test_down_when_host_now_resolves_to_private_address(
    checker, upstream, dns
):
    dns["example.com"] = ["10.0.0.5"]

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "URL points to a disallowed destination"
    assert upstream.requests == []


async def test_down_on_connection_error(checker, upstream):
    upstream.handler = _raising(httpx.ConnectError("refused"))

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Connection failed"
    assert result.response_time_ms is None


async def test_down_on_tls_error(checker, upstream):
    def handler(request):
        raise httpx.ConnectError("handshake") from ssl.SSLError("bad certificate")

    upstream.handler = handler

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "TLS handshake failed"


async def test_down_on_other_http_errors(checker, upstream):
    upstream.handler = _raising(httpx.RemoteProtocolError("garbage"))

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Request failed (RemoteProtocolError)"


async def test_next_address_is_tried_when_connection_fails(checker, upstream):
    def handler(request):
        if request.url.host == "8.8.8.8":
            raise httpx.ConnectError("unreachable")
        return _response(200)

    upstream.handler = handler

    result = await _check(checker, url="http://api.example.org/")

    assert result.status == CheckStatus.UP
    assert [request.url.host for request in upstream.requests] == [
        "8.8.8.8",
        "2606:4700:4700::1111",
    ]


async def test_down_when_all_addresses_fail(checker, upstream):
    upstream.handler = _raising(httpx.ConnectError("unreachable"))

    result = await _check(checker, url="http://api.example.org/")

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Connection failed"
    assert len(upstream.requests) == 2


# --- проверка: параметры запроса --------------------------------------------


async def test_connects_to_validated_address_and_keeps_host(checker, upstream):
    await _check(checker, url="https://example.com/health?x=1")

    (request,) = upstream.requests
    assert request.method == "GET"
    assert request.url.host == "93.184.216.34"
    assert request.url.raw_path == b"/health?x=1"
    assert request.headers["host"] == "example.com"
    assert request.extensions["sni_hostname"] == "example.com"


async def test_host_header_includes_non_default_port(checker, upstream):
    await _check(checker, url="http://api.example.org:8080/v1")

    (request,) = upstream.requests
    assert request.url.port == 8080
    assert request.headers["host"] == "api.example.org:8080"


async def test_ipv6_literal_url(checker, upstream):
    result = await _check(checker, url="http://[2606:4700:4700::1111]/")

    assert result.status == CheckStatus.UP
    (request,) = upstream.requests
    assert request.url.host == "2606:4700:4700::1111"
    assert request.headers["host"] == "[2606:4700:4700::1111]"


async def test_request_timeout_comes_from_monitor_settings(checker, upstream):
    await _check(checker, timeout=7)

    (request,) = upstream.requests
    assert request.extensions["timeout"] == {
        "connect": 7,
        "read": 7,
        "write": 7,
        "pool": 7,
    }


# --- проверка: размер ответа -------------------------------------------------


async def test_large_response_is_not_downloaded_completely(checker, upstream):
    stream = _EndlessStream()
    upstream.handler = lambda request: _response(200, stream=stream)

    result = await _check(checker, timeout=5)

    assert result.status == CheckStatus.UP
    assert result.http_status_code == 200
    assert stream.sent <= MAX_RESPONSE_BYTES + _EndlessStream.CHUNK
    assert stream.closed


# --- проверка: перенаправления ----------------------------------------------


async def test_follows_relative_redirect(checker, upstream):
    def handler(request):
        if request.url.path == "/health":
            return _response(301, location="/new")
        return _response(200)

    upstream.handler = handler

    result = await _check(checker)

    assert result.status == CheckStatus.UP
    assert result.http_status_code == 200
    assert [request.url.path for request in upstream.requests] == ["/health", "/new"]


async def test_follows_redirect_to_another_public_host(checker, upstream):
    def handler(request):
        if request.headers["host"] == "example.com":
            return _response(302, location="https://other.example.org/x")
        return _response(200)

    upstream.handler = handler

    result = await _check(checker)

    assert result.status == CheckStatus.UP
    first, second = upstream.requests
    assert second.url.host == "1.1.1.1"
    assert second.headers["host"] == "other.example.org"
    assert second.extensions["sni_hostname"] == "other.example.org"


@pytest.mark.parametrize(
    "location",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://localhost/",
        "http://internal.example.com/",
        "//127.0.0.1/x",
        "file:///etc/passwd",
        "ftp://example.com/",
        "https://user:pw@example.com/",
    ],
)
async def test_redirect_to_disallowed_destination_is_blocked(
    checker, upstream, location
):
    upstream.handler = lambda request: _response(302, location=location)

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Redirected to a disallowed destination"
    assert len(upstream.requests) == 1


async def test_redirect_to_unresolvable_host(checker, upstream):
    upstream.handler = lambda request: _response(
        302, location="https://missing.example.net/"
    )

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "DNS resolution failed"
    assert len(upstream.requests) == 1


async def test_redirect_loop_is_stopped(checker, upstream):
    upstream.handler = lambda request: _response(302, location="/loop")

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == f"Too many redirects (limit {MAX_REDIRECTS})"
    assert len(upstream.requests) == MAX_REDIRECTS + 1


async def test_redirect_is_not_followed_when_monitor_expects_it(checker, upstream):
    upstream.handler = lambda request: _response(301, location="/new")

    result = await _check(checker, expected=301)

    assert result.status == CheckStatus.UP
    assert result.http_status_code == 301
    assert len(upstream.requests) == 1


async def test_other_redirect_status_is_down_when_expecting_a_redirect(
    checker, upstream
):
    upstream.handler = lambda request: _response(302, location="/new")

    result = await _check(checker, expected=301)

    assert result.status == CheckStatus.DOWN
    assert result.error_message == "Unexpected status code 302, expected 301"
    assert len(upstream.requests) == 1


async def test_redirect_without_location_is_the_final_response(checker, upstream):
    upstream.handler = lambda request: _response(302)

    result = await _check(checker)

    assert result.status == CheckStatus.DOWN
    assert result.http_status_code == 302


# --- секретные данные --------------------------------------------------------


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: _response(503),
        _raising(httpx.ConnectError("refused")),
        _raising(httpx.ReadTimeout("slow")),
        _raising(httpx.RemoteProtocolError("garbage")),
        lambda request: _response(302, location=f"http://127.0.0.1/?token={SECRET}"),
        lambda request: _response(302, location=f"/loop?token={SECRET}"),
    ],
)
async def test_error_message_never_contains_url_parts(checker, upstream, handler):
    upstream.handler = handler

    result = await _check(checker, url=f"https://example.com/health?token={SECRET}")

    assert result.status == CheckStatus.DOWN
    assert result.error_message
    assert SECRET not in result.error_message
    assert "example.com" not in result.error_message


def test_http_libraries_are_not_logged_verbosely():
    try:
        configure_logging("DEBUG")

        assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
        assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING
    finally:
        configure_logging("WARNING")


# --- API-маршрут -------------------------------------------------------------


async def test_check_endpoint_returns_and_stores_up_result(
    client, alice, session_factory
):
    monitor = await _create_monitor(client, alice)

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
    )

    assert response.status_code == 201
    body = response.json()
    assert uuid.UUID(body["id"])
    assert body["monitor_id"] == monitor["id"]
    assert body["status"] == "UP"
    assert body["http_status_code"] == 200
    assert isinstance(body["response_time_ms"], int)
    assert body["error_message"] is None
    assert body["checked_at"]

    (stored,) = await _stored_checks(session_factory)
    assert str(stored.id) == body["id"]
    assert str(stored.monitor_id) == monitor["id"]
    assert stored.status == "UP"
    assert stored.http_status_code == 200
    assert stored.response_time_ms == body["response_time_ms"]
    assert stored.error_message is None
    assert stored.checked_at is not None


async def test_check_endpoint_stores_down_for_http_error(
    client, alice, upstream, session_factory
):
    upstream.handler = lambda request: _response(503)
    monitor = await _create_monitor(client, alice)

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "DOWN"
    assert body["http_status_code"] == 503
    assert body["error_message"] == "Unexpected status code 503, expected 200"
    (stored,) = await _stored_checks(session_factory)
    assert stored.status == "DOWN"
    assert stored.http_status_code == 503


async def test_check_endpoint_stores_down_for_timeout(
    client, alice, upstream, session_factory
):
    upstream.handler = _raising(httpx.ReadTimeout("slow"))
    monitor = await _create_monitor(client, alice, timeout_seconds=3)

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "DOWN"
    assert body["http_status_code"] is None
    assert body["response_time_ms"] is None
    assert body["error_message"] == "Request timed out after 3s"
    (stored,) = await _stored_checks(session_factory)
    assert stored.status == "DOWN"


async def test_check_endpoint_uses_monitor_settings(client, alice, upstream):
    upstream.handler = lambda request: _response(204)
    monitor = await _create_monitor(
        client,
        alice,
        url="http://api.example.org:8080/v1/status?x=1",
        expected_status_code=204,
        timeout_seconds=7,
    )

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
    )

    assert response.json()["status"] == "UP"
    (request,) = upstream.requests
    assert request.headers["host"] == "api.example.org:8080"
    assert request.url.raw_path == b"/v1/status?x=1"
    assert request.extensions["timeout"]["read"] == 7


async def test_every_check_is_stored_separately(client, alice, session_factory):
    monitor = await _create_monitor(client, alice)

    first = await client.post(f"{MONITORS_URL}/{monitor['id']}/check", headers=alice)
    second = await client.post(f"{MONITORS_URL}/{monitor['id']}/check", headers=alice)

    assert first.json()["id"] != second.json()["id"]
    assert len(await _stored_checks(session_factory)) == 2


async def test_inactive_monitor_can_be_checked_manually(client, alice):
    monitor = await _create_monitor(client, alice, is_active=False)

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
    )

    assert response.status_code == 201
    assert response.json()["status"] == "UP"


async def test_check_of_unknown_monitor_returns_404(
    client, alice, upstream, session_factory
):
    response = await client.post(
        f"{MONITORS_URL}/{uuid.uuid4()}/check", headers=alice
    )

    assert response.status_code == 404
    assert upstream.requests == []
    assert await _stored_checks(session_factory) == []


async def test_check_of_foreign_monitor_returns_404(
    client, alice, bob, upstream, session_factory
):
    monitor = await _create_monitor(client, alice)

    response = await client.post(f"{MONITORS_URL}/{monitor['id']}/check", headers=bob)

    assert response.status_code == 404
    assert upstream.requests == []
    assert await _stored_checks(session_factory) == []


async def test_check_requires_authentication(client, alice, upstream):
    monitor = await _create_monitor(client, alice)

    response = await client.post(f"{MONITORS_URL}/{monitor['id']}/check")

    assert response.status_code == 401
    assert upstream.requests == []


async def test_check_rejects_invalid_monitor_id(client, alice):
    response = await client.post(f"{MONITORS_URL}/not-a-uuid/check", headers=alice)

    assert response.status_code == 422


async def test_check_does_not_log_url_secrets(client, alice, caplog):
    monitor = await _create_monitor(
        client, alice, url=f"https://example.com/health?token={SECRET}"
    )

    with caplog.at_level(logging.INFO):
        response = await client.post(
            f"{MONITORS_URL}/{monitor['id']}/check", headers=alice
        )

    assert response.status_code == 201
    assert "checked: UP" in caplog.text
    assert SECRET not in caplog.text
    assert SECRET not in response.text


# --- история проверок, статистика монитора и обзорная панель -----------------


async def _insert_check(session_factory, monitor_id, status, response_time, checked_at):
    async with session_factory() as session:
        check = MonitorCheck(
            monitor_id=uuid.UUID(monitor_id),
            status=status,
            http_status_code=200 if status == "UP" else 503,
            response_time_ms=response_time,
            error_message=None if status == "UP" else "upstream error",
            checked_at=checked_at,
        )
        session.add(check)
        await session.commit()
        return check


async def test_history_paginates_and_sorts_by_checked_at(client, alice, session_factory):
    from datetime import UTC, datetime, timedelta

    monitor = await _create_monitor(client, alice)
    start = datetime.now(UTC)
    await _insert_check(session_factory, monitor["id"], "UP", 100, start)
    await _insert_check(session_factory, monitor["id"], "DOWN", 200, start + timedelta(seconds=1))
    await _insert_check(session_factory, monitor["id"], "UP", 300, start + timedelta(seconds=2))

    newest = await client.get(
        f"{MONITORS_URL}/{monitor['id']}/checks?limit=2&offset=0&order=desc",
        headers=alice,
    )
    assert newest.status_code == 200
    assert newest.json()["total"] == 3
    assert newest.json()["limit"] == 2
    assert [item["response_time_ms"] for item in newest.json()["items"]] == [300, 200]

    oldest = await client.get(
        f"{MONITORS_URL}/{monitor['id']}/checks?limit=1&offset=1&order=asc",
        headers=alice,
    )
    assert oldest.status_code == 200
    assert [item["response_time_ms"] for item in oldest.json()["items"]] == [200]


async def test_post_history_endpoint_matches_get_pagination_contract(
    client, alice, session_factory
):
    from datetime import UTC, datetime, timedelta

    monitor = await _create_monitor(client, alice)
    start = datetime.now(UTC)
    await _insert_check(session_factory, monitor["id"], "UP", 110, start)
    await _insert_check(
        session_factory, monitor["id"], "DOWN", 220, start + timedelta(seconds=1)
    )

    response = await client.post(
        f"{MONITORS_URL}/{monitor['id']}/checks?limit=1&offset=0&order=desc",
        headers=alice,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["limit"] == 1
    assert body["offset"] == 0
    assert len(body["items"]) == 1
    assert body["items"][0]["response_time_ms"] == 220


async def test_history_rejects_invalid_pagination(client, alice):
    monitor = await _create_monitor(client, alice)
    assert (await client.get(
        f"{MONITORS_URL}/{monitor['id']}/checks?limit=0", headers=alice
    )).status_code == 422
    assert (await client.get(
        f"{MONITORS_URL}/{monitor['id']}/checks?order=sideways", headers=alice
    )).status_code == 422


async def test_monitor_stats_calculate_uptime_and_average(client, alice, session_factory):
    from datetime import UTC, datetime, timedelta

    monitor = await _create_monitor(client, alice)
    start = datetime.now(UTC)
    await _insert_check(session_factory, monitor["id"], "UP", 100, start)
    await _insert_check(session_factory, monitor["id"], "UP", 200, start + timedelta(seconds=1))
    await _insert_check(session_factory, monitor["id"], "DOWN", 300, start + timedelta(seconds=2))

    response = await client.get(f"{MONITORS_URL}/{monitor['id']}/stats", headers=alice)

    assert response.status_code == 200
    body = response.json()
    assert body["total_checks"] == 3
    assert body["up_checks"] == 2
    assert body["down_checks"] == 1
    assert body["uptime_percentage"] == 66.67
    assert body["average_response_time_ms"] == 200
    assert body["current_status"] == "DOWN"
    assert body["last_checked_at"]


async def test_empty_monitor_stats_return_unknown_and_zero(client, alice):
    monitor = await _create_monitor(client, alice)

    response = await client.get(f"{MONITORS_URL}/{monitor['id']}/stats", headers=alice)

    assert response.status_code == 200
    body = response.json()
    assert body["total_checks"] == 0
    assert body["up_checks"] == 0
    assert body["down_checks"] == 0
    assert body["uptime_percentage"] == 0
    assert body["average_response_time_ms"] is None
    assert body["last_checked_at"] is None
    assert body["current_status"] == "UNKNOWN"


async def test_dashboard_aggregates_only_current_users_monitors(
    client, alice, bob, session_factory
):
    from datetime import UTC, datetime

    own = await _create_monitor(client, alice, name="own")
    await _create_monitor(client, alice, name="empty")
    foreign = await _create_monitor(client, bob, name="foreign")
    now = datetime.now(UTC)
    from datetime import timedelta
    await _insert_check(session_factory, own["id"], "UP", 100, now)
    await _insert_check(session_factory, own["id"], "DOWN", 300, now + timedelta(seconds=1))

    response = await client.get("/api/v1/dashboard", headers=alice)

    assert response.status_code == 200
    body = response.json()
    assert body["total_monitors"] == 2
    assert body["up_monitors"] == 0
    assert body["down_monitors"] == 1
    assert body["unknown_monitors"] == 1
    assert body["average_response_time_ms"] == 200
    assert body["uptime_percentage"] == 50

    bob_dashboard = await client.get("/api/v1/dashboard", headers=bob)
    assert bob_dashboard.json()["total_monitors"] == 1
    assert bob_dashboard.json()["unknown_monitors"] == 1


async def test_history_and_stats_hide_foreign_monitor(client, alice, bob):
    monitor = await _create_monitor(client, alice)

    history = await client.get(
        f"{MONITORS_URL}/{monitor['id']}/checks", headers=bob
    )
    stats = await client.get(
        f"{MONITORS_URL}/{monitor['id']}/stats", headers=bob
    )

    assert history.status_code == 404
    assert stats.status_code == 404


async def test_dashboard_requires_authentication(client):
    assert (await client.get("/api/v1/dashboard")).status_code == 401
