# Copyright (c) 2026
"""
Retain validated bank operation references on synced transactions.
"""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Existing rows have no verified reference.
    """
    op.execute("ALTER TABLE transactions ADD COLUMN bank_operation TEXT")


def downgrade() -> None:
    """
    Remove operation references.
    """
    op.execute("ALTER TABLE transactions DROP COLUMN bank_operation")
