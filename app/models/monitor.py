import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.url_safety import MAX_URL_LENGTH
from app.db.base import Base

MAX_NAME_LENGTH = 100
MIN_INTERVAL_SECONDS = 60
MAX_INTERVAL_SECONDS = 86_400
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 60
MIN_STATUS_CODE = 100
MAX_STATUS_CODE = 599


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Monitor(Base):
    __tablename__ = "monitors"
    __table_args__ = (
        CheckConstraint(
            f"interval_seconds >= {MIN_INTERVAL_SECONDS} "
            f"AND interval_seconds <= {MAX_INTERVAL_SECONDS}",
            name="interval_seconds_range",
        ),
        CheckConstraint(
            f"timeout_seconds >= {MIN_TIMEOUT_SECONDS} "
            f"AND timeout_seconds <= {MAX_TIMEOUT_SECONDS}",
            name="timeout_seconds_range",
        ),
        CheckConstraint(
            f"expected_status_code >= {MIN_STATUS_CODE} "
            f"AND expected_status_code <= {MAX_STATUS_CODE}",
            name="expected_status_code_range",
        ),
        # Позволяет воркеру находить мониторы, которым пора проверяться,
        # без полного сканирования таблицы.
        Index("ix_monitors_is_active_next_check_at", "is_active", "next_check_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH), nullable=False)
    url: Mapped[str] = mapped_column(String(MAX_URL_LENGTH), nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
    )
    # Момент (UTC), начиная с которого воркер может запустить следующую проверку.
    # Новый монитор проверяется сразу; воркер сдвигает это время вперёд при захвате
    # монитора и ещё раз после завершения проверки.
    next_check_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )
