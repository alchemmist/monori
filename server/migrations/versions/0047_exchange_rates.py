# Copyright (c) 2026
"""
Add reporting preferences and shared quotes without changing ledger history.
"""

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Allow replay when bootstrap adopts a validated, unstamped current schema.
    """
    if (
        not op.get_bind()
        .exec_driver_sql("SELECT 1 FROM pragma_table_info('users') WHERE name='base_currency'")
        .first()
    ):
        op.execute("ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB'")
    op.execute("""
CREATE TABLE IF NOT EXISTS exchange_rates (
  day TEXT NOT NULL,
  code TEXT NOT NULL,
  rub_per_unit REAL NOT NULL,
  source TEXT NOT NULL DEFAULT 'cbr',
  PRIMARY KEY (day, code)
)
""")
    op.execute("CREATE INDEX IF NOT EXISTS idx_rates_code ON exchange_rates (code, day)")


def downgrade() -> None:
    """
    Refuse to discard quotes or custom reporting preferences.
    """
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM exchange_rates UNION ALL SELECT 1 FROM users"
            " WHERE base_currency <> 'RUB' LIMIT 1"
        )
        .first()
    ):
        msg = "Archive and clear rates and reset base currencies before downgrading to 0046"
        raise RuntimeError(msg)
    op.execute("DROP TABLE exchange_rates")
    op.execute("ALTER TABLE users DROP COLUMN base_currency")
