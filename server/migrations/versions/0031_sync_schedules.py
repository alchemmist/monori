# Copyright (c) 2026
"""Opt-in incremental schedules. No implicit consent for existing connections."""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store only consent, timing and opaque scope and slot identifiers."""
    op.execute("""
CREATE TABLE sync_schedules (
  connection_id INTEGER PRIMARY KEY REFERENCES bank_connections (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  bindings TEXT NOT NULL,
  timezone TEXT NOT NULL,
  hours INTEGER NOT NULL CHECK (hours IN (6, 12, 24)),
  next_at INTEGER NOT NULL,
  slot_key TEXT NOT NULL UNIQUE,
  outcome TEXT NOT NULL,
  enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
)
""")


def downgrade() -> None:
    """Revoke schedules without changing imported data."""
    op.execute("DROP TABLE sync_schedules")
