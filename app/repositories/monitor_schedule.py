"""Доступ к БД для воркера проверок.

Все моменты времени — ``datetime`` с часовым поясом UTC.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.monitor import Monitor


@dataclass(frozen=True)
class DueMonitor:
    """Монитор, захваченный воркером, со всеми данными для проверки.

    Это простая копия строки: пока идёт проверка, воркер не держит ORM-объекты
    (а значит, и соединение с БД).
    """

    id: uuid.UUID
    url: str
    interval_seconds: int
    timeout_seconds: int
    expected_status_code: int


class MonitorScheduleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claim_due(
        self, *, now: datetime, limit: int, lease: timedelta
    ) -> list[DueMonitor]:
        """Атомарно захватывает до ``limit`` активных мониторов, которым пора проверяться.

        Захваченному монитору ставится ``next_check_at = now + lease``, поэтому для
        других воркеров он больше не «просрочен». Если воркер упадёт, не сообщив
        результат, аренда (lease) просто истечёт, и монитор будет взят снова.

        От захвата одного монитора несколькими воркерами защищают две вещи:

        * ``FOR UPDATE SKIP LOCKED`` (PostgreSQL): параллельные воркеры пропускают
          строки, которые уже захватывает другой воркер, а не ждут их.
        * ``UPDATE`` повторяет условие «пора проверять», поэтому строка, которую
          кто-то уже сдвинул вперёд, не будет захвачена дважды в любой СУБД.

        Транзакцией управляет вызывающий код и сам делает commit.
        """
        candidates = (
            select(Monitor.id)
            .where(Monitor.is_active.is_(True), Monitor.next_check_at <= now)
            .order_by(Monitor.next_check_at, Monitor.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        ids = (await self._session.execute(candidates)).scalars().all()
        if not ids:
            return []

        result = await self._session.execute(
            update(Monitor)
            .where(
                Monitor.id.in_(ids),
                Monitor.is_active.is_(True),
                Monitor.next_check_at <= now,
            )
            # ``updated_at`` присваивается самому себе, чтобы не сработал ``onupdate``
            # колонки: планирование — это не правка монитора пользователем.
            .values(next_check_at=now + lease, updated_at=Monitor.updated_at)
            .returning(
                Monitor.id,
                Monitor.url,
                Monitor.interval_seconds,
                Monitor.timeout_seconds,
                Monitor.expected_status_code,
            )
            .execution_options(synchronize_session=False)
        )
        return [
            DueMonitor(
                id=row.id,
                url=row.url,
                interval_seconds=row.interval_seconds,
                timeout_seconds=row.timeout_seconds,
                expected_status_code=row.expected_status_code,
            )
            for row in result.all()
        ]

    async def reschedule(
        self, *, monitor_id: uuid.UUID, next_check_at: datetime
    ) -> bool:
        """Устанавливает время следующей проверки.

        Возвращает ``False``, если монитора уже нет (его удалили во время проверки).
        Транзакцией управляет вызывающий код.
        """
        result = await self._session.execute(
            update(Monitor)
            .where(Monitor.id == monitor_id)
            .values(next_check_at=next_check_at, updated_at=Monitor.updated_at)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount > 0
