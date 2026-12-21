# Copyright (c) 2026
"""Persist dashboard geometry independently of ledger data."""

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store one revisioned layout per user."""
    op.execute("""
CREATE TABLE IF NOT EXISTS dashboard_layouts (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);
""")


def downgrade() -> None:
    """Remove saved dashboard layouts."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM dashboard_layouts LIMIT 1").first():
        msg = "Archive and remove dashboard layouts before downgrading to 0040"
        raise RuntimeError(msg)
    op.execute("DROP TABLE dashboard_layouts")
