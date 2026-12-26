# Copyright (c) 2026
"""Persist bounded temporary retries for the current scheduled slot."""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing schedules start with no retries consumed."""
    op.execute(
        "ALTER TABLE sync_schedules ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0"
        " CHECK (retry_count BETWEEN 0 AND 3)"
    )


def downgrade() -> None:
    """Do not let older workers replay a pending retry."""
    op.execute("UPDATE sync_schedules SET enabled=0,outcome='failed' WHERE outcome='retry_wait'")
    op.execute("ALTER TABLE sync_schedules DROP COLUMN retry_count")
