import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.exceptions import UnsafeUrlError
from app.core.url_safety import MAX_URL_LENGTH, parse_public_url
from app.models.monitor import (
    MAX_INTERVAL_SECONDS,
    MAX_NAME_LENGTH,
    MAX_STATUS_CODE,
    MAX_TIMEOUT_SECONDS,
    MIN_INTERVAL_SECONDS,
    MIN_STATUS_CODE,
    MIN_TIMEOUT_SECONDS,
)

DEFAULT_INTERVAL_SECONDS = 300
DEFAULT_TIMEOUT_SECONDS = 10
DEFAULT_EXPECTED_STATUS_CODE = 200


def _validate_monitor_url(value: str) -> str:
    try:
        parse_public_url(value)
    except UnsafeUrlError as exc:
        raise ValueError(str(exc)) from None
    return value


MonitorName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH),
]
MonitorUrl = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_URL_LENGTH),
    AfterValidator(_validate_monitor_url),
]
IntervalSeconds = Annotated[
    int, Field(ge=MIN_INTERVAL_SECONDS, le=MAX_INTERVAL_SECONDS)
]
TimeoutSeconds = Annotated[int, Field(ge=MIN_TIMEOUT_SECONDS, le=MAX_TIMEOUT_SECONDS)]
ExpectedStatusCode = Annotated[int, Field(ge=MIN_STATUS_CODE, le=MAX_STATUS_CODE)]


class MonitorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: MonitorName
    url: MonitorUrl
    interval_seconds: IntervalSeconds = DEFAULT_INTERVAL_SECONDS
    timeout_seconds: TimeoutSeconds = DEFAULT_TIMEOUT_SECONDS
    expected_status_code: ExpectedStatusCode = DEFAULT_EXPECTED_STATUS_CODE
    is_active: bool = True


class MonitorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: MonitorName | None = None
    url: MonitorUrl | None = None
    interval_seconds: IntervalSeconds | None = None
    timeout_seconds: TimeoutSeconds | None = None
    expected_status_code: ExpectedStatusCode | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_provided_fields(self) -> "MonitorUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} must not be null")
        return self


class MonitorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    url: str
    interval_seconds: int
    timeout_seconds: int
    expected_status_code: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
