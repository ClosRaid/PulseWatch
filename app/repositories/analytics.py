import uuid
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.monitor import Monitor
from app.models.monitor_check import MonitorCheck


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_checks(
        self, monitor_id: uuid.UUID, *, limit: int, offset: int, order: str
    ) -> tuple[list[MonitorCheck], int]:
        count_result = await self._session.execute(
            select(func.count(MonitorCheck.id)).where(
                MonitorCheck.monitor_id == monitor_id
            )
        )
        total = int(count_result.scalar_one())
        ordering = (
            (MonitorCheck.checked_at.asc(), MonitorCheck.id.asc())
            if order == "asc"
            else (MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
        )
        result = await self._session.execute(
            select(MonitorCheck)
            .where(MonitorCheck.monitor_id == monitor_id)
            .order_by(*ordering)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), total

    async def monitor_stats(self, monitor_id: uuid.UUID) -> dict[str, Any]:
        result = await self._session.execute(
            select(
                func.count(MonitorCheck.id).label("total_checks"),
                func.sum(case((MonitorCheck.status == "UP", 1), else_=0)).label("up_checks"),
                func.sum(case((MonitorCheck.status == "DOWN", 1), else_=0)).label("down_checks"),
                func.avg(MonitorCheck.response_time_ms).label("average_response_time_ms"),
                func.max(MonitorCheck.checked_at).label("last_checked_at"),
            ).where(MonitorCheck.monitor_id == monitor_id)
        )
        row = result.one()
        latest_status = await self._session.scalar(
            select(MonitorCheck.status)
            .where(MonitorCheck.monitor_id == monitor_id)
            .order_by(MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
            .limit(1)
        )
        total = int(row.total_checks or 0)
        up = int(row.up_checks or 0)
        return {
            "monitor_id": monitor_id,
            "total_checks": total,
            "up_checks": up,
            "down_checks": int(row.down_checks or 0),
            "uptime_percentage": round(up / total * 100, 2) if total else 0.0,
            "average_response_time_ms": (
                round(float(row.average_response_time_ms), 2)
                if row.average_response_time_ms is not None
                else None
            ),
            "last_checked_at": row.last_checked_at,
            "current_status": latest_status or "UNKNOWN",
        }

    async def dashboard(self, user_id: uuid.UUID) -> dict[str, Any]:
        latest_status = (
            select(MonitorCheck.status)
            .where(MonitorCheck.monitor_id == Monitor.id)
            .order_by(MonitorCheck.checked_at.desc(), MonitorCheck.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        monitor_result = await self._session.execute(
            select(
                func.count(Monitor.id).label("total_monitors"),
                func.sum(case((latest_status == "UP", 1), else_=0)).label("up_monitors"),
                func.sum(case((latest_status == "DOWN", 1), else_=0)).label("down_monitors"),
                func.sum(case((latest_status.is_(None), 1), else_=0)).label("unknown_monitors"),
            ).where(Monitor.user_id == user_id)
        )
        monitors = monitor_result.one()

        checks_result = await self._session.execute(
            select(
                func.count(MonitorCheck.id).label("total_checks"),
                func.sum(case((MonitorCheck.status == "UP", 1), else_=0)).label("up_checks"),
                func.avg(MonitorCheck.response_time_ms).label("average_response_time_ms"),
            )
            .join(Monitor, Monitor.id == MonitorCheck.monitor_id)
            .where(Monitor.user_id == user_id)
        )
        checks = checks_result.one()
        total_checks = int(checks.total_checks or 0)
        up_checks = int(checks.up_checks or 0)
        return {
            "total_monitors": int(monitors.total_monitors or 0),
            "up_monitors": int(monitors.up_monitors or 0),
            "down_monitors": int(monitors.down_monitors or 0),
            "unknown_monitors": int(monitors.unknown_monitors or 0),
            "average_response_time_ms": (
                round(float(checks.average_response_time_ms), 2)
                if checks.average_response_time_ms is not None
                else None
            ),
            "uptime_percentage": (
                round(up_checks / total_checks * 100, 2) if total_checks else 0.0
            ),
        }
