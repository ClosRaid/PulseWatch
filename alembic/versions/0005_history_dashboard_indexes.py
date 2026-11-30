"""improve monitor check history index

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30 19:00:00.000000
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index(
        "ix_monitor_checks_monitor_id_checked_at", table_name="monitor_checks"
    )
    op.create_index(
        "ix_monitor_checks_monitor_id_checked_at",
        "monitor_checks",
        ["monitor_id", "checked_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_monitor_checks_monitor_id_checked_at", table_name="monitor_checks"
    )
    op.create_index(
        "ix_monitor_checks_monitor_id_checked_at",
        "monitor_checks",
        ["monitor_id", "checked_at"],
        unique=False,
    )
