# Copyright (c) 2026
"""Preserve the account-scoped CSV identity across ledger edits."""

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Use the last known identity for pre-existing imports."""
    op.execute(
        "ALTER TABLE transactions ADD COLUMN import_account_id INTEGER "
        "REFERENCES accounts(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE transactions ADD COLUMN import_hash TEXT")
    op.execute(
        "UPDATE transactions SET import_account_id=account_id, import_hash=hash "
        "WHERE source='import'"
    )
    op.execute("CREATE INDEX idx_tx_import_account ON transactions (import_account_id)")


def downgrade() -> None:
    """Drop deduplication history without modifying ledger values."""
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM transactions WHERE import_account_id IS NOT NULL "
            "AND import_hash<>hash LIMIT 1"
        )
        .first()
    ):
        msg = "Archive changed CSV identities before downgrading to 0044"
        raise RuntimeError(msg)
    op.execute("DROP INDEX idx_tx_import_account")
    op.execute("ALTER TABLE transactions DROP COLUMN import_hash")
    op.execute("ALTER TABLE transactions DROP COLUMN import_account_id")
