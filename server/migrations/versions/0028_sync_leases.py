# Copyright (c) 2026
"""Fence finite manual sync writes across API processes."""

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing connections begin unclaimed."""
    op.execute("""
CREATE TABLE sync_leases (
  connection_id INTEGER PRIMARY KEY REFERENCES bank_connections (id) ON DELETE CASCADE,
  token TEXT NOT NULL,
  expires_at INTEGER NOT NULL
)
""")


def downgrade() -> None:
    """Drop transient ownership, preserving requests and receipts."""
    op.execute("DROP TABLE sync_leases")
