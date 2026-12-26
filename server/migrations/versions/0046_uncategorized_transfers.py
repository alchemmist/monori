# Copyright (c) 2026
"""Remove live transfer categories without changing the categories saved for a split."""

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Treat existing boundary transfers like all other transfers."""
    op.execute(
        "UPDATE transactions SET category_id=NULL"
        " WHERE transfer_id IS NOT NULL AND category_id IS NOT NULL"
    )


def downgrade() -> None:
    """Refuse to invent budget categories required by the old application."""
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM transfers t"
            " JOIN transactions outgoing ON outgoing.id=t.out_tx_id"
            " JOIN transactions incoming ON incoming.id=t.in_tx_id"
            " JOIN accounts a ON a.id=outgoing.account_id"
            " JOIN accounts b ON b.id=incoming.account_id"
            " WHERE a.off_budget<>b.off_budget LIMIT 1"
        )
        .first()
    ):
        message = "Split transfers across the budget boundary before downgrading"
        raise RuntimeError(message)
