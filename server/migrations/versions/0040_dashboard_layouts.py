# Copyright (c) 2026
"""Persist dashboard geometry independently of ledger data."""

from alembic import op

revision = "0040"
down_revision = "0039"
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
    op.execute("DROP TABLE dashboard_layouts")
