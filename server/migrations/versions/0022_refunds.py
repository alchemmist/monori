# Copyright (c) 2026
"""
Links between refunds and their original purchases.
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Create refund links.
    """
    op.execute(
        """
        CREATE TABLE refund_links (
        refund_tx_id INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
        original_tx_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
        CHECK (refund_tx_id <> original_tx_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_refund_links_original ON refund_links (original_tx_id)")


def downgrade() -> None:
    """
    Remove refund links.
    """
    if op.get_bind().exec_driver_sql("SELECT 1 FROM refund_links LIMIT 1").first():
        msg = "Downgrade would discard refund_links data"
        raise RuntimeError(msg)
    op.execute("DROP TABLE refund_links")
