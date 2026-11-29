import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.monitor_check import CheckStatus


class MonitorCheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    monitor_id: uuid.UUID
    status: CheckStatus
    http_status_code: int | None
    response_time_ms: int | None
    error_message: str | None
    checked_at: datetime
