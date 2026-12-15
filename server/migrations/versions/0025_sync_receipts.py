# Copyright (c) 2026
"""Bind every routed import batch to its single-window delivery."""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing batches have no proven source or attempt identity."""
    op.execute("""
CREATE TABLE sync_receipts (
  attempt_id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  snapshot_at TEXT NOT NULL,
  summary TEXT NOT NULL
)
""")
    op.execute("""
CREATE INDEX idx_sync_receipts_source ON sync_receipts (user_id, connection_id, account_id)
""")
    op.execute("""
CREATE TABLE sync_receipt_batches (
  batch_id INTEGER PRIMARY KEY REFERENCES import_batches (id) ON DELETE CASCADE,
  attempt_id TEXT NOT NULL REFERENCES sync_receipts (attempt_id) ON DELETE CASCADE
)
""")
    op.execute("""
CREATE INDEX idx_sync_receipt_batches_attempt ON sync_receipt_batches (attempt_id)
""")


def downgrade() -> None:
    """Retain imported transactions and coverage."""
    op.execute("DROP TABLE sync_receipt_batches")
    op.execute("DROP TABLE sync_receipts")
