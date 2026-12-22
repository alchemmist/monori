# Copyright (c) 2026
"""Allow individual income allocations to refund purchases."""

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep the original income category available for unlinking."""
    op.execute("""CREATE TABLE split_refunds (
    source_uid TEXT PRIMARY KEY NOT NULL REFERENCES splits(uid) ON DELETE CASCADE,
    original_tx_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    part_uid TEXT REFERENCES splits(uid) DEFERRABLE INITIALLY DEFERRED
)""")
    op.execute("""CREATE INDEX idx_split_refunds_original ON split_refunds(original_tx_id)""")
    op.execute("""CREATE VIEW refund_credits AS
    SELECT refund_tx_id, original_tx_id, part_uid, NULL AS source_uid, NULL AS credit
    FROM refund_links
    UNION ALL
    SELECT s.transaction_id, r.original_tx_id, r.part_uid, r.source_uid, s.amount
    FROM split_refunds r JOIN splits s ON s.uid=r.source_uid""")
    op.execute("""CREATE VIEW ledger_splits AS
    SELECT s.*, r.original_tx_id, r.part_uid,
           COALESCE(p.category_id,t.category_id) AS refund_category
    FROM splits s LEFT JOIN split_refunds r ON r.source_uid=s.uid
    LEFT JOIN transactions t ON t.id=r.original_tx_id LEFT JOIN splits p ON p.uid=r.part_uid""")


def downgrade() -> None:
    """Do not silently discard existing links."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM split_refunds LIMIT 1").first():
        msg = "Unlink split credits before downgrading"
        raise RuntimeError(msg)
    op.execute("DROP VIEW ledger_splits")
    op.execute("DROP VIEW refund_credits")
    op.execute("DROP TABLE split_refunds")
