# Copyright (c) 2026
"""
Store ordered transaction rules per ledger.
"""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Keep keyword categorization as the fallback during transition.
    """
    op.execute("""
CREATE TABLE IF NOT EXISTS transaction_rules (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);
""")


def downgrade() -> None:
    """
    Remove custom rule sets.
    """
    if op.get_bind().exec_driver_sql("SELECT 1 FROM transaction_rules LIMIT 1").first():
        msg = "Archive and remove transaction rules before downgrading to 0038"
        raise RuntimeError(msg)
    op.execute("DROP TABLE transaction_rules")
