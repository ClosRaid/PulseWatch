import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.monitor_check import MonitorCheck
from app.models.user import User
from app.repositories.monitor_check import MonitorCheckRepository
from app.services.http_checker import HttpChecker
from app.services.monitor import MonitorService

logger = logging.getLogger(__name__)


class MonitorCheckService:
    def __init__(self, session: AsyncSession, checker: HttpChecker) -> None:
        self._session = session
        self._monitors = MonitorService(session)
        self._checks = MonitorCheckRepository(session)
        self._checker = checker

    async def check_now(self, user: User, monitor_id: uuid.UUID) -> MonitorCheck:
        """Run a check with the monitor's settings and store the result."""
        monitor = await self._monitors.get(user, monitor_id)
        monitor_id = monitor.id
        url = monitor.url
        timeout_seconds = monitor.timeout_seconds
        expected_status_code = monitor.expected_status_code

        # Запрос может выполняться до ``timeout_seconds``; не удерживаем соединение
        # из пула базы данных на всё время ожидания ответа.
        await self._session.rollback()

        result = await self._checker.check(
            url=url,
            timeout_seconds=timeout_seconds,
            expected_status_code=expected_status_code,
        )
        check = await self._checks.create(
            monitor_id=monitor_id,
            status=result.status.value,
            http_status_code=result.http_status_code,
            response_time_ms=result.response_time_ms,
            error_message=result.error_message,
            checked_at=result.checked_at,
        )
        await self._session.commit()

        # URL намеренно не записывается в журнал: он может содержать секретные данные.
        logger.info("Monitor %s checked: %s", monitor_id, result.status.value)
        return check
