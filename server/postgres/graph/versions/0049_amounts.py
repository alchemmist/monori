# Copyright (c) 2026
"""Preserve all historical amounts and allow unknown conversions."""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"


def upgrade() -> None:
    """Add nullable amounts without rewriting history."""
    op.add_column("transactions", sa.Column("base_amount", sa.BigInteger(), nullable=True))
    op.add_column(
        "transactions", sa.Column("actual_account_amount", sa.BigInteger(), nullable=True)
    )
