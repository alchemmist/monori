# Copyright (c) 2026
"""Remember finite manual requests without saving credentials or login challenges."""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Only new keyed requests have a replay identity."""
    op.execute("""
CREATE TABLE sync_requests (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  request_key TEXT NOT NULL,
  request_plan TEXT NOT NULL,
  PRIMARY KEY (user_id, connection_id, request_key)
)
""")


def downgrade() -> None:
    """Keep the ledger and source receipts."""
    op.execute("DROP TABLE sync_requests")
