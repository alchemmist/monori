# Copyright (c) 2026
"""
Recurring transaction templates and generated occurrences.
"""

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Store schedules and record each due date once per schedule.
    """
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
  transaction_id INTEGER REFERENCES transactions (id) ON DELETE SET NULL,
  reminder_pending INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (recurring_id, due_date),
  UNIQUE (transaction_id)
);
""")
    op.execute("""
CREATE TRIGGER IF NOT EXISTS recurring_category_sign
BEFORE UPDATE OF group_id ON categories
WHEN EXISTS (SELECT 1 FROM recurring_transactions AS r
  INNER JOIN category_groups AS g ON g.id = new.group_id
  INNER JOIN category_group_types AS t ON g.type_id = t.id
  WHERE r.category_id = old.id AND (r.amount < 0) <> (t.transaction_sign < 0))
BEGIN SELECT RAISE(ABORT, 'category sign mismatch'); END;
""")
    op.execute("""
CREATE TRIGGER IF NOT EXISTS recurring_group_sign
BEFORE UPDATE OF type_id ON category_groups
WHEN EXISTS (SELECT 1 FROM recurring_transactions AS r
  INNER JOIN categories AS c ON r.category_id = c.id
  INNER JOIN category_group_types AS t ON t.id = new.type_id
  WHERE c.group_id = old.id AND (r.amount < 0) <> (t.transaction_sign < 0))
BEGIN SELECT RAISE(ABORT, 'category sign mismatch'); END;
""")


def downgrade() -> None:
    """
    Protect schedules and occurrence history from data loss.
    """
    rows = op.get_bind().exec_driver_sql(
        "SELECT 1 FROM recurring_transactions UNION ALL SELECT 1 FROM recurring_occurrences LIMIT 1"
    )
    if rows.first():
        msg = "Archive and remove recurring transactions and occurrences before downgrading to 0046"
        raise RuntimeError(msg)
    op.execute("DROP TRIGGER recurring_category_sign")
    op.execute("DROP TRIGGER recurring_group_sign")
    op.execute("DROP TABLE recurring_occurrences")
    op.execute("DROP TABLE recurring_transactions")
