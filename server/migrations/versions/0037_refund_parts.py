# Copyright (c) 2026
"""Persist the exact split allocation targeted by a credit."""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Existing links remain whole-purchase links."""
    op.execute(
        "ALTER TABLE refund_links ADD COLUMN part_uid TEXT REFERENCES splits(uid)"
        " DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute("CREATE INDEX idx_refund_part ON refund_links(part_uid)")


def downgrade() -> None:
    """Never silently retarget credits to a whole receipt."""
    if (
        op.get_bind()
        .exec_driver_sql("SELECT 1 FROM refund_links WHERE part_uid IS NOT NULL LIMIT 1")
        .first()
    ):
        msg = "Unlink split refunds before downgrading"
        raise RuntimeError(msg)
    op.execute("DROP INDEX idx_refund_part")
    op.execute("ALTER TABLE refund_links DROP COLUMN part_uid")
