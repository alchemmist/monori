# Copyright (c) 2026
"""Checkpoint bounded range deliveries alongside source progress."""

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Leave legacy single-window journals unchanged."""
    op.execute("ALTER TABLE sync_runs ADD COLUMN window_progress TEXT")


def downgrade() -> None:
    """Keep committed transactions and receipts."""
    op.execute("ALTER TABLE sync_runs DROP COLUMN window_progress")
