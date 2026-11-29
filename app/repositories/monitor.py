import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.monitor import Monitor


class MonitorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, *, user_id: uuid.UUID, **fields: Any) -> Monitor:
        monitor = Monitor(user_id=user_id, **fields)
        self._session.add(monitor)
        await self._session.flush()
        return monitor

    async def list_for_user(self, user_id: uuid.UUID) -> Sequence[Monitor]:
        result = await self._session.execute(
            select(Monitor)
            .where(Monitor.user_id == user_id)
            .order_by(Monitor.created_at.desc(), Monitor.id)
        )
        return result.scalars().all()

    async def get_for_user(
        self, monitor_id: uuid.UUID, user_id: uuid.UUID
    ) -> Monitor | None:
        result = await self._session.execute(
            select(Monitor).where(
                Monitor.id == monitor_id,
                Monitor.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def update(self, monitor: Monitor, fields: dict[str, Any]) -> Monitor:
        for field_name, value in fields.items():
            setattr(monitor, field_name, value)
        await self._session.flush()
        return monitor

    async def delete(self, monitor: Monitor) -> None:
        await self._session.delete(monitor)
        await self._session.flush()
