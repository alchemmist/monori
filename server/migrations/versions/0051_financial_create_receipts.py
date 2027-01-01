# Copyright (c) 2026
"""Preserve successful keyed financial creates across retries."""

from alembic import op

revision = "0051"
down_revision = "0050"


def upgrade() -> None:
    """Existing ledger rows have no client key to backfill."""
    op.execute("""
CREATE TABLE IF NOT EXISTS financial_create_receipts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  result_id TEXT NOT NULL,
  PRIMARY KEY (user_id, idempotency_key)
)
""")


def downgrade() -> None:
    """Never silently discard retry protection."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM financial_create_receipts LIMIT 1").first():
        msg = "Cannot downgrade with financial create receipts"
        raise RuntimeError(msg)
    op.execute("DROP TABLE financial_create_receipts")
