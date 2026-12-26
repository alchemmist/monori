# Copyright (c) 2026
"""Record verified source observations only; never backfill from transaction dates."""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep observations only while their source binding remains valid."""
    op.execute("""
CREATE TABLE sync_coverage (
  batch_id INTEGER PRIMARY KEY REFERENCES import_batches (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  start_day TEXT NOT NULL,
  end_day TEXT NOT NULL CHECK (start_day <= end_day),
  snapshot_at TEXT NOT NULL,
  evidence TEXT NOT NULL CHECK (evidence IN ('export', 'empty', 'crossed_start', 'history_end'))
)
""")
    op.execute("""
CREATE INDEX idx_sync_coverage_source
ON sync_coverage (user_id, connection_id, account_id, start_day, end_day)
""")
    op.execute("""
CREATE TRIGGER invalidate_account_id_coverage
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
WHEN old.user_id IS NOT new.user_id
OR old.connection_id IS NOT new.connection_id
OR old.bank_ref IS NOT new.bank_ref
BEGIN
DELETE FROM sync_coverage
WHERE account_id = old.id;
END
""")
    op.execute("""
CREATE TRIGGER invalidate_connection_id_coverage
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
WHEN old.user_id IS NOT new.user_id
OR old.bank IS NOT new.bank
OR old.kind IS NOT new.kind
OR old.credentials_encrypted IS NOT new.credentials_encrypted
BEGIN
DELETE FROM sync_coverage
WHERE connection_id = old.id;
END
""")


def downgrade() -> None:
    """Forget observations without deleting imported transactions."""
    op.execute("DROP TRIGGER invalidate_connection_id_coverage")
    op.execute("DROP TRIGGER invalidate_account_id_coverage")
    op.execute("DROP TABLE sync_coverage")
