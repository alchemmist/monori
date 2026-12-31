# Copyright (c) 2026
"""Private APNs registrations and coalesced delivery work."""

import sqlite3

from alembic import op

revision = "0050"
down_revision = "0049"


def _begin_write() -> None:
    db = op.get_bind().connection.driver_connection
    if isinstance(db, sqlite3.Connection) and not db.in_transaction:
        op.execute("BEGIN IMMEDIATE")


def _create(statement: str) -> None:
    name = statement.split()[5]
    existing = (
        op.get_bind()
        .exec_driver_sql("SELECT sql FROM sqlite_master WHERE name=?", (name,))
        .scalar()
    )
    if existing is None:
        op.execute(statement)
    elif existing.split() != statement.replace("IF NOT EXISTS ", "").split():
        message = f"Incompatible existing push schema: {name}"
        raise RuntimeError(message)


def upgrade() -> None:
    """Start empty; never reconstruct historical notifications."""
    _begin_write()
    _create("""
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
    _create("""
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
    _create("""
CREATE INDEX IF NOT EXISTS idx_push_available ON push_outbox (available)
""")


def downgrade() -> None:
    """Require deliberate revocation before losing subscriptions."""
    _begin_write()
    if op.get_bind().exec_driver_sql("SELECT 1 FROM push_devices LIMIT 1").first():
        msg = "Revoke push registrations before downgrade"
        raise RuntimeError(msg)
    op.execute("DROP TABLE push_outbox")
    op.execute("DROP TABLE push_devices")
