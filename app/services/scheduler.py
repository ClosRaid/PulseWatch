"""Периодические проверки мониторов.

``MonitorScheduler`` работает внутри процесса воркера (см. ``app.worker``).
Он регулярно захватывает мониторы, у которых наступил ``next_check_at``, проверяет
их параллельно (не более ``max_concurrency`` одновременно), сохраняет каждый
результат и сдвигает ``next_check_at`` вперёд.

В сообщениях об ошибках и в логах никогда не бывает URL монитора, потому что в нём
могут быть секреты (например, в query-строке).
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models.monitor import MAX_TIMEOUT_SECONDS
from app.models.monitor_check import CheckStatus
from app.repositories.monitor_check import MonitorCheckRepository
from app.repositories.monitor_schedule import DueMonitor, MonitorScheduleRepository
from app.services.http_checker import CheckResult, HttpChecker

logger = logging.getLogger(__name__)

# ``HttpChecker`` сам соблюдает таймаут монитора. Этот запас позволяет ему
# сработать первым; жёсткий лимит ниже — лишь страховка на случай зависшей проверки.
HARD_TIMEOUT_GRACE_SECONDS = 5

# Сколько захваченный монитор остаётся «занятым». Срок должен быть больше самой
# долгой возможной проверки (``MAX_TIMEOUT_SECONDS + HARD_TIMEOUT_GRACE_SECONDS``)
# плюс время на сохранение результата, иначе другой воркер мог бы запустить ту же
# проверку, пока она ещё идёт. Если воркер упадёт, его мониторы снова станут
# «просроченными» после истечения аренды.
CLAIM_LEASE = timedelta(seconds=MAX_TIMEOUT_SECONDS + 30)

CHECK_TIMED_OUT_MESSAGE = "Check exceeded its time limit"
CHECK_FAILED_MESSAGE = "Check failed unexpectedly"


@dataclass(frozen=True)
class SchedulerConfig:
    poll_interval_seconds: float
    max_concurrency: int
    batch_size: int
    shutdown_timeout_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "SchedulerConfig":
        return cls(
            poll_interval_seconds=settings.worker_poll_interval_seconds,
            max_concurrency=settings.worker_max_concurrency,
            batch_size=settings.worker_batch_size,
            shutdown_timeout_seconds=settings.worker_shutdown_timeout_seconds,
        )


class MonitorScheduler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        checker: HttpChecker,
        config: SchedulerConfig,
    ) -> None:
        self._session_factory = session_factory
        self._checker = checker
        self._config = config
        self._in_flight: set[asyncio.Task[None]] = set()
        # Устанавливается при завершении любой проверки, чтобы освободившийся слот
        # занимался сразу, а не на следующем опросе.
        self._slot_freed = asyncio.Event()

    async def run(self, stop_event: asyncio.Event) -> None:
        """Работает до установки ``stop_event``, затем ждёт завершения текущих проверок."""
        logger.info(
            "Scheduler started (max_concurrency=%d, batch_size=%d, poll_interval=%gs)",
            self._config.max_concurrency,
            self._config.batch_size,
            self._config.poll_interval_seconds,
        )
        try:
            while not stop_event.is_set():
                claimed = await self.tick()
                if claimed == self._config.batch_size and self._free_slots() > 0:
                    # Просрочена целая пачка, значит, могут ждать и другие мониторы.
                    continue
                await self._sleep(stop_event)
        finally:
            await self._drain()
            logger.info("Scheduler stopped")

    async def tick(self) -> int:
        """Захватывает просроченные мониторы и запускает проверки. Возвращает их число.

        Захватывается столько мониторов, сколько есть свободных слотов, поэтому
        захваченный монитор стартует сразу, и его аренда не тратится на ожидание в
        очереди. Если БД недоступна, ошибка логируется, а следующий tick повторит попытку.
        """
        limit = min(self._config.batch_size, self._free_slots())
        if limit <= 0:
            return 0
        try:
            due = await self._claim(limit)
        except Exception:
            logger.exception("Could not claim due monitors")
            return 0

        for monitor in due:
            task = asyncio.create_task(self._process(monitor))
            self._in_flight.add(task)
            task.add_done_callback(self._on_task_done)
        if due:
            logger.debug("Started %d check(s)", len(due))
        return len(due)

    async def wait_idle(self) -> None:
        """Ждёт завершения всех уже запущенных проверок."""
        while self._in_flight:
            await asyncio.wait(set(self._in_flight))

    def _free_slots(self) -> int:
        return self._config.max_concurrency - len(self._in_flight)

    async def _claim(self, limit: int) -> list[DueMonitor]:
        async with self._session_factory() as session:
            due = await MonitorScheduleRepository(session).claim_due(
                now=datetime.now(UTC), limit=limit, lease=CLAIM_LEASE
            )
            await session.commit()
        return due

    async def _process(self, monitor: DueMonitor) -> None:
        result = await self._run_check(monitor)
        try:
            await self._save(monitor, result)
        except Exception:
            # Ничего не теряется: монитор остаётся захваченным до конца аренды,
            # после чего будет проверен снова.
            logger.exception("Could not save the result for monitor %s", monitor.id)

    async def _run_check(self, monitor: DueMonitor) -> CheckResult:
        """Выполняет одну проверку; результат возвращается всегда, что бы ни случилось."""
        try:
            async with asyncio.timeout(
                monitor.timeout_seconds + HARD_TIMEOUT_GRACE_SECONDS
            ):
                return await self._checker.check(
                    url=monitor.url,
                    timeout_seconds=monitor.timeout_seconds,
                    expected_status_code=monitor.expected_status_code,
                )
        except TimeoutError:
            logger.warning("Check of monitor %s exceeded its time limit", monitor.id)
            return _failed(CHECK_TIMED_OUT_MESSAGE)
        except Exception as exc:
            # В лог попадает только тип исключения: в его тексте может быть URL.
            logger.error(
                "Check of monitor %s failed unexpectedly: %s",
                monitor.id,
                type(exc).__name__,
            )
            return _failed(CHECK_FAILED_MESSAGE)

    async def _save(self, monitor: DueMonitor, result: CheckResult) -> None:
        # Следующая проверка отсчитывается от конца текущей, поэтому медленные
        # проверки не накладываются друг на друга.
        next_check_at = datetime.now(UTC) + timedelta(seconds=monitor.interval_seconds)
        async with self._session_factory() as session:
            still_exists = await MonitorScheduleRepository(session).reschedule(
                monitor_id=monitor.id, next_check_at=next_check_at
            )
            if still_exists:
                await MonitorCheckRepository(session).create(
                    monitor_id=monitor.id,
                    status=result.status.value,
                    http_status_code=result.http_status_code,
                    response_time_ms=result.response_time_ms,
                    error_message=result.error_message,
                    checked_at=result.checked_at,
                )
            await session.commit()

        if still_exists:
            logger.info("Monitor %s checked: %s", monitor.id, result.status.value)
        else:
            logger.info("Monitor %s was deleted during its check", monitor.id)

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        self._in_flight.discard(task)
        self._slot_freed.set()
        if not task.cancelled() and task.exception() is not None:
            # ``_process`` сам обрабатывает свои ошибки; это последняя линия защиты.
            logger.error(
                "Check task crashed: %s", type(task.exception()).__name__
            )

    async def _sleep(self, stop_event: asyncio.Event) -> None:
        """Спит до конца интервала опроса, освобождения слота или сигнала остановки."""
        waiters = {
            asyncio.ensure_future(stop_event.wait()),
            asyncio.ensure_future(self._slot_freed.wait()),
        }
        try:
            await asyncio.wait(
                waiters,
                timeout=self._config.poll_interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for waiter in waiters:
                waiter.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)
        self._slot_freed.clear()

    async def _drain(self) -> None:
        """Даёт текущим проверкам ``shutdown_timeout_seconds`` на завершение, затем отменяет."""
        pending = set(self._in_flight)
        if not pending:
            return
        logger.info("Waiting for %d running check(s) to finish", len(pending))
        _, unfinished = await asyncio.wait(
            pending, timeout=self._config.shutdown_timeout_seconds
        )
        if unfinished:
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
            logger.warning(
                "Cancelled %d unfinished check(s); their monitors will be checked "
                "again when the claim lease runs out",
                len(unfinished),
            )


def _failed(message: str) -> CheckResult:
    return CheckResult(
        status=CheckStatus.DOWN,
        http_status_code=None,
        response_time_ms=None,
        error_message=message,
        checked_at=datetime.now(UTC),
    )
