import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.monitor_check import MonitorCheck


class MonitorCheckRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        monitor_id: uuid.UUID,
        status: str,
        http_status_code: int | None,
        response_time_ms: int | None,
        error_message: str | None,
        checked_at: datetime,
    ) -> MonitorCheck:
        check = MonitorCheck(
            monitor_id=monitor_id,
            status=status,
            http_status_code=http_status_code,
            response_time_ms=response_time_ms,
            error_message=error_message,
            checked_at=checked_at,
        )
        self._session.add(check)
        await self._session.flush()
        return check
