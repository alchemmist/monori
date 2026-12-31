# Copyright (c) 2026
"""Private APNs registrations and coalesced delivery work."""

from alembic import op

revision = "0050"
down_revision = "0049"


def upgrade() -> None:
    """Start empty; never reconstruct historical notifications."""
    op.execute("""
CREATE TABLE IF NOT EXISTS push_devices (
  registration TEXT NOT NULL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  installation TEXT NOT NULL,
  environment TEXT NOT NULL,
  topic TEXT NOT NULL,
  digest TEXT NOT NULL UNIQUE,
  encrypted TEXT NOT NULL,
  UNIQUE (user_id, installation)
)
""")
    op.execute("""
CREATE TABLE IF NOT EXISTS push_outbox (
  registration TEXT NOT NULL REFERENCES push_devices (registration) ON DELETE CASCADE,
  event TEXT NOT NULL,
  batch TEXT NOT NULL,
  attempts INTEGER NOT NULL,
  available INTEGER NOT NULL,
  expires INTEGER NOT NULL,
  PRIMARY KEY (registration, event)
)
""")
    op.execute("""
CREATE INDEX IF NOT EXISTS idx_push_available ON push_outbox (available)
""")


def downgrade() -> None:
    """Require deliberate revocation before losing subscriptions."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM push_devices LIMIT 1").first():
        msg = "Revoke push registrations before downgrade"
        raise RuntimeError(msg)
    op.execute("DROP TABLE push_outbox")
    op.execute("DROP TABLE push_devices")
