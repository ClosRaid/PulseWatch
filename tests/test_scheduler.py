import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core import url_safety
from app.core.config import Settings
from app.core.exceptions import UrlResolutionError
from app.models import Base, Monitor, MonitorCheck, User
from app.repositories.monitor_schedule import DueMonitor, MonitorScheduleRepository
from app.services import scheduler as scheduler_module
from app.services.http_checker import HttpChecker
from app.services.scheduler import (
    CHECK_FAILED_MESSAGE,
    CHECK_TIMED_OUT_MESSAGE,
    CLAIM_LEASE,
    MonitorScheduler,
    SchedulerConfig,
)

URL = "https://example.com/health"
SECRET = "s3cr3t-token"

FAKE_DNS = {
    "example.com": ["93.184.216.34"],
    "other.example.org": ["1.1.1.1"],
}


# --- тестовые заглушки ------------------------------------------------------


class _Stream(httpx.AsyncByteStream):
    """Тело ответа отдаётся потоком, то есть читается так же, как настоящее."""

    async def __aiter__(self):
        for chunk in ():
            yield chunk

    async def aclose(self) -> None:
        pass


def _response(status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code, stream=_Stream())


class _Upstream:
    """Поддельный удалённый сервер.

    Запоминает запросы и считает, сколько их обслуживается одновременно.
    ``gate`` удерживает каждый запрос, пока не будет установлен, а ``delay``
    делает ответы медленными.
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.handler = lambda request: _response(200)
        self.gate: asyncio.Event | None = None
        self.delay = 0.0
        self.started = asyncio.Event()
        self.active = 0
        self.max_active = 0

    async def __call__(self, request: httpx.Request):
        self.requests.append(request)
        self.started.set()
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.delay:
                await asyncio.sleep(self.delay)
            return self.handler(request)
        finally:
            self.active -= 1


class _SerializedSessions:
    """Выдаёт сессии БД строго по одной.

    У SQLite в памяти, который используется в тестах, одно общее соединение,
    поэтому две сессии не должны быть открыты одновременно. В PostgreSQL такого
    ограничения нет.
    """

    def __init__(self, factory: async_sessionmaker) -> None:
        self._factory = factory
        self._lock = asyncio.Lock()

    def __call__(self):
        return self._session()

    @asynccontextmanager
    async def _session(self):
        async with self._lock:
            async with self._factory() as session:
                yield session


class _FlakyChecker:
    """Проверка, которая падает с исключением для URL, содержащих ``broken``."""

    def __init__(self, real: HttpChecker) -> None:
        self._real = real

    async def check(self, *, url, timeout_seconds, expected_status_code):
        if "broken" in url:
            raise RuntimeError(f"unexpected failure for {url}")
        return await self._real.check(
            url=url,
            timeout_seconds=timeout_seconds,
            expected_status_code=expected_status_code,
        )


class _HangingChecker:
    """Проверка, которая игнорирует собственный таймаут и никогда не отвечает."""

    async def check(self, *, url, timeout_seconds, expected_status_code):
        await asyncio.sleep(3600)


# --- фикстуры и вспомогательные функции -------------------------------------


@pytest.fixture(autouse=True)
def dns(monkeypatch):
    async def resolve(hostname, port):
        try:
            return FAKE_DNS[hostname]
        except KeyError:
            raise UrlResolutionError("Host name could not be resolved") from None

    monkeypatch.setattr(url_safety, "_resolve", resolve)


@pytest.fixture
def upstream():
    return _Upstream()


@pytest_asyncio.fixture
async def checker(upstream):
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as http:
        yield HttpChecker(http)


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield _SerializedSessions(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


def _make_scheduler(session_factory, checker, **overrides) -> MonitorScheduler:
    config = {
        "poll_interval_seconds": 0.01,
        "max_concurrency": 10,
        "batch_size": 20,
        "shutdown_timeout_seconds": 1.0,
    }
    config.update(overrides)
    return MonitorScheduler(session_factory, checker, SchedulerConfig(**config))


@pytest.fixture
def scheduler(session_factory, checker):
    return _make_scheduler(session_factory, checker)


async def _add_monitor(
    session_factory,
    *,
    url: str = URL,
    is_active: bool = True,
    interval_seconds: int = 60,
    timeout_seconds: int = 5,
    expected_status_code: int = 200,
    next_check_in: timedelta | None = timedelta(minutes=-1),
) -> uuid.UUID:
    """Создаёт монитор; при ``next_check_in=None`` берётся значение модели по умолчанию."""
    async with session_factory() as session:
        user = User(email=f"{uuid.uuid4()}@example.com", password_hash="hash")
        session.add(user)
        await session.flush()
        extra = {}
        if next_check_in is not None:
            extra["next_check_at"] = datetime.now(UTC) + next_check_in
        monitor = Monitor(
            user_id=user.id,
            name="Site",
            url=url,
            interval_seconds=interval_seconds,
            timeout_seconds=timeout_seconds,
            expected_status_code=expected_status_code,
            is_active=is_active,
            **extra,
        )
        session.add(monitor)
        await session.commit()
        return monitor.id


async def _get_monitor(session_factory, monitor_id: uuid.UUID) -> Monitor:
    async with session_factory() as session:
        monitor = await session.get(Monitor, monitor_id)
        assert monitor is not None
        return monitor


async def _stored_checks(session_factory) -> list[MonitorCheck]:
    async with session_factory() as session:
        result = await session.execute(select(MonitorCheck))
        return list(result.scalars().all())


async def _wait_for_checks(session_factory, count: int, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while len(await _stored_checks(session_factory)) < count:
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"fewer than {count} checks were stored in time")
        await asyncio.sleep(0.02)


def _utc(value: datetime) -> datetime:
    """SQLite возвращает datetime без часового пояса; все значения хранятся в UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@asynccontextmanager
async def _running(scheduler: MonitorScheduler):
    stop_event = asyncio.Event()
    runner = asyncio.create_task(scheduler.run(stop_event))
    try:
        yield stop_event, runner
    finally:
        stop_event.set()
        await asyncio.wait_for(runner, timeout=5)


# --- поиск мониторов, которым пора проверяться ------------------------------


async def test_due_monitor_is_checked_and_result_is_stored(
    session_factory, scheduler, upstream
):
    monitor_id = await _add_monitor(session_factory)

    assert await scheduler.tick() == 1
    await scheduler.wait_idle()

    (check,) = await _stored_checks(session_factory)
    assert check.monitor_id == monitor_id
    assert check.status == "UP"
    assert check.http_status_code == 200
    assert check.error_message is None
    assert len(upstream.requests) == 1


async def test_monitor_that_is_not_due_is_not_checked(
    session_factory, scheduler, upstream
):
    await _add_monitor(session_factory, next_check_in=timedelta(minutes=5))

    assert await scheduler.tick() == 0
    await scheduler.wait_idle()

    assert upstream.requests == []
    assert await _stored_checks(session_factory) == []


async def test_inactive_monitor_is_not_checked(session_factory, scheduler, upstream):
    await _add_monitor(session_factory, is_active=False)

    assert await scheduler.tick() == 0

    assert upstream.requests == []


async def test_new_monitor_is_due_immediately(session_factory, scheduler, upstream):
    await _add_monitor(session_factory, next_check_in=None)

    assert await scheduler.tick() == 1
    await scheduler.wait_idle()

    assert len(upstream.requests) == 1


async def test_check_uses_the_settings_of_the_monitor(
    session_factory, scheduler, upstream
):
    upstream.handler = lambda request: _response(204)
    await _add_monitor(
        session_factory,
        url="https://other.example.org:8080/v1/status?x=1",
        expected_status_code=204,
        timeout_seconds=7,
    )

    await scheduler.tick()
    await scheduler.wait_idle()

    (request,) = upstream.requests
    assert request.headers["host"] == "other.example.org:8080"
    assert request.url.raw_path == b"/v1/status?x=1"
    assert request.extensions["timeout"]["read"] == 7
    (check,) = await _stored_checks(session_factory)
    assert check.status == "UP"


async def test_loop_checks_a_monitor_when_its_time_comes(
    session_factory, checker, upstream
):
    scheduler = _make_scheduler(session_factory, checker)
    await _add_monitor(session_factory, next_check_in=timedelta(seconds=0.5))

    async with _running(scheduler):
        await asyncio.sleep(0.1)
        assert upstream.requests == []

        await _wait_for_checks(session_factory, 1)

    assert len(upstream.requests) == 1


# --- время следующей проверки -----------------------------------------------


async def test_next_check_is_scheduled_after_a_successful_check(
    session_factory, scheduler
):
    monitor_id = await _add_monitor(session_factory, interval_seconds=120)
    before = datetime.now(UTC)

    await scheduler.tick()
    await scheduler.wait_idle()

    next_check_at = _utc((await _get_monitor(session_factory, monitor_id)).next_check_at)
    assert next_check_at >= before + timedelta(seconds=120)
    assert next_check_at <= datetime.now(UTC) + timedelta(seconds=120)


async def test_next_check_is_scheduled_after_a_failed_check(
    session_factory, scheduler, upstream
):
    upstream.handler = lambda request: _response(503)
    monitor_id = await _add_monitor(session_factory, interval_seconds=120)
    before = datetime.now(UTC)

    await scheduler.tick()
    await scheduler.wait_idle()

    (check,) = await _stored_checks(session_factory)
    assert check.status == "DOWN"
    assert check.http_status_code == 503
    next_check_at = _utc((await _get_monitor(session_factory, monitor_id)).next_check_at)
    assert next_check_at >= before + timedelta(seconds=120)


async def test_finished_monitor_is_not_checked_again_before_its_interval(
    session_factory, scheduler, upstream
):
    await _add_monitor(session_factory)
    await scheduler.tick()
    await scheduler.wait_idle()

    assert await scheduler.tick() == 0

    assert len(upstream.requests) == 1


async def test_scheduling_does_not_change_updated_at(session_factory, scheduler):
    monitor_id = await _add_monitor(session_factory)
    before = (await _get_monitor(session_factory, monitor_id)).updated_at

    await scheduler.tick()
    await scheduler.wait_idle()

    assert (await _get_monitor(session_factory, monitor_id)).updated_at == before


# --- захват: проверки не запускаются дважды ---------------------------------


async def test_claimed_monitor_is_not_claimed_again_until_lease_expires(
    session_factory,
):
    monitor_id = await _add_monitor(session_factory, interval_seconds=300)
    now = datetime.now(UTC)

    async def claim(at: datetime) -> list[DueMonitor]:
        async with session_factory() as session:
            due = await MonitorScheduleRepository(session).claim_due(
                now=at, limit=10, lease=CLAIM_LEASE
            )
            await session.commit()
        return due

    first = await claim(now)
    assert first == [
        DueMonitor(
            id=monitor_id,
            url=URL,
            interval_seconds=300,
            timeout_seconds=5,
            expected_status_code=200,
        )
    ]
    claimed_until = _utc((await _get_monitor(session_factory, monitor_id)).next_check_at)
    assert claimed_until == now + CLAIM_LEASE

    assert await claim(now + timedelta(seconds=1)) == []
    # Упавший воркер оставляет после себя аренду; когда она истечёт, монитор
    # снова станет просроченным.
    assert [m.id for m in await claim(now + CLAIM_LEASE + timedelta(seconds=1))] == [
        monitor_id
    ]


async def test_oldest_due_monitors_are_claimed_first(session_factory):
    oldest = await _add_monitor(session_factory, next_check_in=timedelta(minutes=-30))
    middle = await _add_monitor(session_factory, next_check_in=timedelta(minutes=-20))
    await _add_monitor(session_factory, next_check_in=timedelta(minutes=-10))

    async with session_factory() as session:
        due = await MonitorScheduleRepository(session).claim_due(
            now=datetime.now(UTC), limit=2, lease=CLAIM_LEASE
        )
        await session.commit()

    assert {m.id for m in due} == {oldest, middle}


async def test_second_worker_does_not_start_a_check_that_is_running(
    session_factory, checker, upstream
):
    worker_a = _make_scheduler(session_factory, checker)
    worker_b = _make_scheduler(session_factory, checker)
    await _add_monitor(session_factory)
    upstream.gate = asyncio.Event()

    assert await worker_a.tick() == 1
    assert await worker_b.tick() == 0

    upstream.gate.set()
    await worker_a.wait_idle()
    await worker_b.wait_idle()
    assert len(upstream.requests) == 1
    assert len(await _stored_checks(session_factory)) == 1


# --- параллельное выполнение ------------------------------------------------


async def test_running_checks_never_exceed_max_concurrency(
    session_factory, checker, upstream
):
    scheduler = _make_scheduler(session_factory, checker, max_concurrency=2)
    for _ in range(5):
        await _add_monitor(session_factory)
    upstream.gate = asyncio.Event()

    assert await scheduler.tick() == 2
    assert await scheduler.tick() == 0  # все слоты заняты

    upstream.gate.set()
    await scheduler.wait_idle()
    assert await scheduler.tick() == 2  # слоты снова свободны
    await scheduler.wait_idle()


async def test_loop_runs_all_due_monitors_within_the_limit(
    session_factory, checker, upstream
):
    scheduler = _make_scheduler(session_factory, checker, max_concurrency=3)
    for _ in range(8):
        await _add_monitor(session_factory)
    upstream.delay = 0.05

    async with _running(scheduler):
        await _wait_for_checks(session_factory, 8)

    assert len(upstream.requests) == 8  # каждый монитор проверен один раз
    assert upstream.max_active == 3


async def test_batch_size_limits_how_many_monitors_are_claimed_at_once(
    session_factory, checker
):
    scheduler = _make_scheduler(session_factory, checker, batch_size=2)
    for _ in range(5):
        await _add_monitor(session_factory)

    assert await scheduler.tick() == 2
    await scheduler.wait_idle()
    assert await scheduler.tick() == 2
    await scheduler.wait_idle()
    assert await scheduler.tick() == 1
    await scheduler.wait_idle()
    assert await scheduler.tick() == 0


# --- медленные проверки и обработка ошибок ----------------------------------


async def test_slow_check_is_stored_as_down(session_factory, scheduler, upstream):
    upstream.delay = 5
    monitor_id = await _add_monitor(session_factory, timeout_seconds=1)

    await scheduler.tick()
    await scheduler.wait_idle()

    (check,) = await _stored_checks(session_factory)
    assert check.status == "DOWN"
    assert check.error_message == "Request timed out after 1s"
    monitor = await _get_monitor(session_factory, monitor_id)
    assert _utc(monitor.next_check_at) > datetime.now(UTC)


async def test_check_that_ignores_its_timeout_is_stopped(
    session_factory, monkeypatch
):
    monkeypatch.setattr(scheduler_module, "HARD_TIMEOUT_GRACE_SECONDS", 0)
    scheduler = _make_scheduler(session_factory, _HangingChecker())
    monitor_id = await _add_monitor(session_factory, timeout_seconds=1)

    await scheduler.tick()
    await asyncio.wait_for(scheduler.wait_idle(), timeout=5)

    (check,) = await _stored_checks(session_factory)
    assert check.status == "DOWN"
    assert check.error_message == CHECK_TIMED_OUT_MESSAGE
    monitor = await _get_monitor(session_factory, monitor_id)
    assert _utc(monitor.next_check_at) > datetime.now(UTC)


async def test_exception_in_a_check_is_stored_and_does_not_stop_other_checks(
    session_factory, checker, caplog
):
    scheduler = _make_scheduler(session_factory, _FlakyChecker(checker))
    broken_id = await _add_monitor(
        session_factory, url=f"https://example.com/broken?token={SECRET}"
    )
    await _add_monitor(session_factory, url="https://example.com/fine")

    with caplog.at_level(logging.INFO):
        assert await scheduler.tick() == 2
        await scheduler.wait_idle()

    checks = await _stored_checks(session_factory)
    assert sorted(check.status for check in checks) == ["DOWN", "UP"]
    (down,) = [check for check in checks if check.status == "DOWN"]
    assert down.monitor_id == broken_id
    assert down.error_message == CHECK_FAILED_MESSAGE
    broken = await _get_monitor(session_factory, broken_id)
    assert _utc(broken.next_check_at) > datetime.now(UTC)
    assert "RuntimeError" in caplog.text
    assert SECRET not in caplog.text
    assert SECRET not in down.error_message


async def test_failure_to_save_a_result_does_not_crash_and_keeps_the_claim(
    session_factory, scheduler, monkeypatch, caplog
):
    monitor_id = await _add_monitor(session_factory)

    async def failing(self, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(MonitorScheduleRepository, "reschedule", failing)

    with caplog.at_level(logging.ERROR):
        assert await scheduler.tick() == 1
        await scheduler.wait_idle()

    assert "Could not save the result" in caplog.text
    assert await _stored_checks(session_factory) == []
    # Монитор остаётся захваченным, поэтому после окончания аренды его проверят снова.
    monitor = await _get_monitor(session_factory, monitor_id)
    assert _utc(monitor.next_check_at) > datetime.now(UTC) + CLAIM_LEASE / 2
    assert await scheduler.tick() == 0


async def test_failure_to_claim_does_not_crash_and_is_retried(
    session_factory, scheduler, monkeypatch, caplog
):
    await _add_monitor(session_factory)

    async def failing(self, **kwargs):
        raise RuntimeError("database is down")

    with monkeypatch.context() as patched:
        patched.setattr(MonitorScheduleRepository, "claim_due", failing)
        with caplog.at_level(logging.ERROR):
            assert await scheduler.tick() == 0
        assert "Could not claim due monitors" in caplog.text

    assert await scheduler.tick() == 1
    await scheduler.wait_idle()
    assert len(await _stored_checks(session_factory)) == 1


async def test_result_of_a_monitor_deleted_during_its_check_is_dropped(
    session_factory, scheduler, upstream
):
    monitor_id = await _add_monitor(session_factory)
    upstream.gate = asyncio.Event()

    await scheduler.tick()
    await asyncio.wait_for(upstream.started.wait(), timeout=2)
    async with session_factory() as session:
        await session.delete(await session.get(Monitor, monitor_id))
        await session.commit()
    upstream.gate.set()
    await scheduler.wait_idle()

    assert await _stored_checks(session_factory) == []


# --- корректное завершение --------------------------------------------------


async def test_shutdown_waits_for_running_checks(session_factory, checker, upstream):
    scheduler = _make_scheduler(session_factory, checker, shutdown_timeout_seconds=2)
    await _add_monitor(session_factory)
    upstream.gate = asyncio.Event()
    stop_event = asyncio.Event()
    runner = asyncio.create_task(scheduler.run(stop_event))
    try:
        await asyncio.wait_for(upstream.started.wait(), timeout=2)

        stop_event.set()
        await asyncio.sleep(0.1)
        assert not runner.done()  # всё ещё ждёт завершения текущей проверки

        upstream.gate.set()
        await asyncio.wait_for(runner, timeout=2)
    finally:
        if not runner.done():
            runner.cancel()

    (check,) = await _stored_checks(session_factory)
    assert check.status == "UP"


async def test_shutdown_cancels_checks_that_do_not_finish_in_time(
    session_factory, checker, upstream
):
    scheduler = _make_scheduler(
        session_factory, checker, shutdown_timeout_seconds=0.1
    )
    monitor_id = await _add_monitor(session_factory, timeout_seconds=30)
    upstream.gate = asyncio.Event()  # никогда не устанавливается: проверка зависает
    stop_event = asyncio.Event()
    runner = asyncio.create_task(scheduler.run(stop_event))
    try:
        await asyncio.wait_for(upstream.started.wait(), timeout=2)

        stop_event.set()
        await asyncio.wait_for(runner, timeout=2)
    finally:
        if not runner.done():
            runner.cancel()

    assert await _stored_checks(session_factory) == []
    # Монитор по-прежнему захвачен и будет проверен после истечения аренды.
    monitor = await _get_monitor(session_factory, monitor_id)
    assert _utc(monitor.next_check_at) > datetime.now(UTC) + CLAIM_LEASE / 2


async def test_loop_stops_promptly_when_idle(session_factory, checker):
    scheduler = _make_scheduler(session_factory, checker, poll_interval_seconds=30)
    stop_event = asyncio.Event()
    runner = asyncio.create_task(scheduler.run(stop_event))
    await asyncio.sleep(0.05)

    stop_event.set()

    await asyncio.wait_for(runner, timeout=2)


# --- настройки ---------------------------------------------------------------


def test_worker_settings_defaults():
    settings = Settings(_env_file=None)

    assert settings.worker_poll_interval_seconds == 5
    assert settings.worker_max_concurrency == 10
    assert settings.worker_batch_size == 20
    assert settings.worker_shutdown_timeout_seconds == 30


def test_scheduler_config_is_built_from_settings():
    settings = Settings(
        _env_file=None,
        worker_poll_interval_seconds=2,
        worker_max_concurrency=50,
        worker_batch_size=40,
        worker_shutdown_timeout_seconds=15,
    )

    assert SchedulerConfig.from_settings(settings) == SchedulerConfig(
        poll_interval_seconds=2,
        max_concurrency=50,
        batch_size=40,
        shutdown_timeout_seconds=15,
    )


@pytest.mark.parametrize(
    "field",
    [
        "worker_poll_interval_seconds",
        "worker_max_concurrency",
        "worker_batch_size",
    ],
)
def test_worker_settings_reject_zero(field):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: 0})
