# Copyright (c) 2026
"""Fence manual sync deliveries against obsolete source bindings."""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Leave legacy receipts unattributed to any new generation."""
    op.execute("ALTER TABLE sync_receipts ADD COLUMN generation TEXT")
    op.execute("""
CREATE TABLE sync_sources (
  account_id INTEGER PRIMARY KEY REFERENCES accounts (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  generation TEXT NOT NULL UNIQUE
)
""")
    op.execute("""
CREATE INDEX idx_sync_sources_connection ON sync_sources (connection_id, user_id)
""")
    op.execute("""
CREATE TRIGGER invalidate_account_id_source
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
WHEN old.user_id IS NOT new.user_id
OR old.connection_id IS NOT new.connection_id
OR old.bank_ref IS NOT new.bank_ref
BEGIN
DELETE FROM sync_sources
WHERE account_id = old.id;
END
""")
    op.execute("""
CREATE TRIGGER invalidate_connection_id_source
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
WHEN old.user_id IS NOT new.user_id
OR old.bank IS NOT new.bank
OR old.kind IS NOT new.kind
OR old.credentials_encrypted IS NOT new.credentials_encrypted
BEGIN
DELETE FROM sync_sources
WHERE connection_id = old.id;
END
""")


def downgrade() -> None:
    """Keep the ledger, receipts and verified observations."""
    op.execute("DROP TRIGGER invalidate_connection_id_source")
    op.execute("DROP TRIGGER invalidate_account_id_source")
    op.execute("DROP TABLE sync_sources")
    op.execute("ALTER TABLE sync_receipts DROP COLUMN generation")
