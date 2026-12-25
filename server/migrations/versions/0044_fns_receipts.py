# Copyright (c) 2026
"""Keep FNS metadata and matching decisions outside the ledger."""

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store one decision per user and receipt."""
    op.execute("""
CREATE TABLE IF NOT EXISTS fns_receipts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  receipt_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  transaction_id INTEGER REFERENCES transactions (id) ON DELETE SET NULL,
  manual INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, receipt_id),
  UNIQUE (user_id, transaction_id)
);
""")


def downgrade() -> None:
    """Protect manually confirmed links."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM fns_receipts LIMIT 1").first():
        msg = "Archive and remove FNS receipts before downgrading to 0043"
        raise RuntimeError(msg)
    op.execute("DROP TABLE fns_receipts")
