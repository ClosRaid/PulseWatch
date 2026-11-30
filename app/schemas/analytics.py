import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.monitor_check import MonitorCheckRead


class MonitorChecksPage(BaseModel):
    items: list[MonitorCheckRead]
    total: int
    limit: int
    offset: int


class MonitorStatsRead(BaseModel):
    monitor_id: uuid.UUID
    total_checks: int
    up_checks: int
    down_checks: int
    uptime_percentage: float
    average_response_time_ms: float | None
    last_checked_at: datetime | None
    current_status: Literal["UP", "DOWN", "UNKNOWN"]


class DashboardRead(BaseModel):
    total_monitors: int
    up_monitors: int
    down_monitors: int
    unknown_monitors: int
    average_response_time_ms: float | None
    uptime_percentage: float
