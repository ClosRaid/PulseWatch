import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import MonitorNotFoundError
from app.core.url_safety import ensure_url_is_safe
from app.models.monitor import Monitor
from app.models.user import User
from app.repositories.monitor import MonitorRepository


class MonitorService:
    """Monitor operations scoped to one user.

    A monitor of another user is indistinguishable from a missing one, so ids of
    foreign monitors are never confirmed to exist.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._monitors = MonitorRepository(session)

    async def create(self, user: User, data: dict[str, Any]) -> Monitor:
        await ensure_url_is_safe(data["url"])
        monitor = await self._monitors.create(user_id=user.id, **data)
        await self._session.commit()
        return monitor

    async def list_for_user(self, user: User) -> Sequence[Monitor]:
        return await self._monitors.list_for_user(user.id)

    async def get(self, user: User, monitor_id: uuid.UUID) -> Monitor:
        monitor = await self._monitors.get_for_user(monitor_id, user.id)
        if monitor is None:
            raise MonitorNotFoundError
        return monitor

    async def update(
        self, user: User, monitor_id: uuid.UUID, data: dict[str, Any]
    ) -> Monitor:
        monitor = await self.get(user, monitor_id)
        if "url" in data:
            await ensure_url_is_safe(data["url"])
        await self._monitors.update(monitor, data)
        await self._session.commit()
        return monitor

    async def delete(self, user: User, monitor_id: uuid.UUID) -> None:
        monitor = await self.get(user, monitor_id)
        await self._monitors.delete(monitor)
        await self._session.commit()
