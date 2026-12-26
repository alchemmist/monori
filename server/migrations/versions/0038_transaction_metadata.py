# Copyright (c) 2026
"""Keep the currency of the recorded amount and masked card suffix."""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Leave unknown metadata empty."""
    op.execute("ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE transactions ADD COLUMN card TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    """Remove transaction display fields."""
    if (
        op.get_bind()
        .exec_driver_sql("SELECT 1 FROM transactions WHERE currency != '' OR card != '' LIMIT 1")
        .first()
    ):
        msg = "Downgrade would discard transactions data"
        raise RuntimeError(msg)
    op.execute("ALTER TABLE transactions DROP COLUMN card")
    op.execute("ALTER TABLE transactions DROP COLUMN currency")
