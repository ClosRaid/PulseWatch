"""add monitors.next_check_at

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-30 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# Идентификаторы ревизии, используемые Alembic.
revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Существующие мониторы получают текущее время, поэтому воркер проверит их
    # сразу после запуска.
    op.add_column(
        "monitors",
        sa.Column(
            "next_check_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_monitors_is_active_next_check_at",
        "monitors",
        ["is_active", "next_check_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_monitors_is_active_next_check_at", table_name="monitors")
    op.drop_column("monitors", "next_check_at")
