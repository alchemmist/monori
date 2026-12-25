# Copyright (c) 2026
"""
Allow any account type to be excluded from the budget.
"""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Keep every existing account on budget.
    """
    op.execute(
        "ALTER TABLE accounts ADD COLUMN off_budget INTEGER NOT NULL DEFAULT 0"
        " CHECK (off_budget IN (0, 1))"
    )


def downgrade() -> None:
    """
    Prevent a downgrade from silently changing the budget.
    """
    if op.get_bind().exec_driver_sql("SELECT 1 FROM accounts WHERE off_budget=1 LIMIT 1").first():
        message = "Remove tracking accounts before downgrading"
        raise RuntimeError(message)
    op.execute("ALTER TABLE accounts DROP COLUMN off_budget")
