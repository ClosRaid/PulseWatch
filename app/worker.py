"""Воркер проверок: отдельный процесс, который проверяет мониторы по расписанию.

Запуск: ``python -m app.worker``. Он не зависит от процесса API, поэтому мониторы
проверяются независимо от того, пользуется ли кто-то API или фронтендом. Можно
запускать несколько воркеров одновременно: каждый монитор захватит только один.
"""

import asyncio
import logging
import signal

from app.core.config import get_settings
from app.core.http_client import create_http_client
from app.core.logging import configure_logging
from app.db.session import AsyncSessionLocal, engine
from app.services.http_checker import HttpChecker
from app.services.scheduler import MonitorScheduler, SchedulerConfig

logger = logging.getLogger(__name__)


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    """SIGINT (Ctrl+C) и SIGTERM (``docker stop``) запрашивают корректную остановку."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # В цикле событий Windows нельзя добавлять обработчики сигналов.
            signal.signal(
                sig, lambda *_: loop.call_soon_threadsafe(stop_event.set)
            )


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting %s worker (env=%s)", settings.app_name, settings.app_env)

    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)

    http_client = create_http_client()
    scheduler = MonitorScheduler(
        session_factory=AsyncSessionLocal,
        checker=HttpChecker(http_client),
        config=SchedulerConfig.from_settings(settings),
    )
    try:
        await scheduler.run(stop_event)
    finally:
        await http_client.aclose()
        await engine.dispose()
        logger.info("Stopped %s worker", settings.app_name)


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
