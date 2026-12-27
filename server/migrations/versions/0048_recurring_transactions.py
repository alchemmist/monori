# Copyright (c) 2026
"""Recurring transaction templates and generated occurrences."""

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Store schedules and record each due date once per schedule."""
    zone = "SELECT 1 FROM pragma_table_info('users') WHERE name='time_zone'"
    if not op.get_bind().exec_driver_sql(zone).first():
        op.execute("ALTER TABLE users ADD COLUMN time_zone TEXT NOT NULL DEFAULT 'UTC'")
    op.execute("""
CREATE TABLE IF NOT EXISTS recurring_transactions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  category_id INTEGER REFERENCES categories (id) ON DELETE SET NULL,
  payee TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  amount INTEGER NOT NULL,
  frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly', 'yearly')),
  interval INTEGER NOT NULL DEFAULT 1 CHECK (interval > 0),
  start_date TEXT NOT NULL,
  next_date TEXT NOT NULL,
  end_date TEXT,
  auto_create INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_recurring_user\n"
        "ON recurring_transactions (user_id, active, next_date)"
    )
    op.execute("""
CREATE TABLE IF NOT EXISTS recurring_occurrences (
  recurring_id INTEGER NOT NULL REFERENCES recurring_transactions (id) ON DELETE CASCADE,
  due_date TEXT NOT NULL,
  transaction_id INTEGER UNIQUE REFERENCES transactions (id) ON DELETE SET NULL,
  reminder_pending INTEGER NOT NULL DEFAULT 0,
  reminder_snapshot TEXT,
  PRIMARY KEY (recurring_id, due_date)
);
""")


def downgrade() -> None:
    """Protect schedules and occurrence history from data loss."""
    rows = op.get_bind().exec_driver_sql(
        "SELECT 1 FROM recurring_transactions UNION ALL SELECT 1 FROM recurring_occurrences"
        " UNION ALL SELECT 1 FROM users WHERE time_zone <> 'UTC' LIMIT 1"
    )
    if rows.first():
        msg = "Archive and remove recurring transactions and reset time zones before downgrade"
        raise RuntimeError(msg)
    op.execute("DROP TABLE recurring_occurrences")
    op.execute("DROP TABLE recurring_transactions")
    op.execute("ALTER TABLE users DROP COLUMN time_zone")
