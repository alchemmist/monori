# Copyright (c) 2026
"""Record manual progress alongside source receipts."""

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing connections begin unclaimed."""
    op.execute("""
CREATE TABLE sync_runs (
  run_id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL,
  connection_id INTEGER NOT NULL,
  request_key TEXT NOT NULL,
  lease_token TEXT NOT NULL UNIQUE,
  stage TEXT NOT NULL,
  source_count INTEGER NOT NULL,
  committed_sources INTEGER NOT NULL,
  inserted INTEGER NOT NULL,
  skipped INTEGER NOT NULL,
  ordinal INTEGER NOT NULL,
  UNIQUE (user_id, connection_id, request_key),
  FOREIGN KEY (user_id, connection_id, request_key)
  REFERENCES sync_requests (user_id, connection_id, request_key) ON DELETE CASCADE
)
""")


def downgrade() -> None:
    """Drop progress, preserving requests and receipts."""
    op.execute("DROP TABLE sync_runs")
