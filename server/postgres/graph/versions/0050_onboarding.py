# Copyright (c) 2026
"""
Rehearse private onboarding storage and the runtime grant together.
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"


def upgrade() -> None:
    """
    Create the empty table without claiming any existing user has started.
    """
    op.create_table(
        "onboarding_progress",
        sa.Column("user_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("step", sa.BigInteger(), nullable=False),
        sa.Column("completed", sa.BigInteger(), nullable=False),
        sa.Column("skipped", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["public.users.id"],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint("revision BETWEEN 1 AND 9007199254740991"),
        sa.CheckConstraint("step BETWEEN 0 AND 6"),
        sa.CheckConstraint("completed = (step = 6)::INTEGER"),
        sa.CheckConstraint("skipped IN (0, 1) AND completed + skipped <= 1"),
        schema="public",
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.onboarding_progress TO monori_app")
