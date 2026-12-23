# Copyright (c) 2026
"""Invalidate financial pages atomically with the underlying writes."""

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

TRIGGERS = (
    """
CREATE TRIGGER IF NOT EXISTS ledger_accounts_insert
AFTER INSERT ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_accounts_update
AFTER UPDATE ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_accounts_delete
AFTER DELETE ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_insert
AFTER INSERT ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_update
AFTER UPDATE ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_delete
AFTER DELETE ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_insert
AFTER INSERT ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_update
AFTER UPDATE ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_delete
AFTER DELETE ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transfers_insert
AFTER INSERT ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transfers_update
AFTER UPDATE ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transfers_delete
AFTER DELETE ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_categories_insert
AFTER INSERT ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = NEW.group_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_categories_update
AFTER UPDATE ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = OLD.group_id)
     OR id = (SELECT g.user_id FROM category_groups g WHERE g.id = NEW.group_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_categories_delete
AFTER DELETE ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = OLD.group_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_budgets_insert
AFTER INSERT ON budgets
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = NEW.category_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_budgets_update
AFTER UPDATE ON budgets
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = OLD.category_id)
     OR id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = NEW.category_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_budgets_delete
AFTER DELETE ON budgets
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = OLD.category_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transactions_insert
AFTER INSERT ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = NEW.account_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transactions_update
AFTER UPDATE ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = OLD.account_id)
     OR id = (SELECT a.user_id FROM accounts a
    WHERE a.id = NEW.account_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_transactions_delete
AFTER DELETE ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = OLD.account_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_splits_insert
AFTER INSERT ON splits
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.transaction_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_splits_update
AFTER UPDATE ON splits
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.transaction_id)
     OR id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.transaction_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_splits_delete
AFTER DELETE ON splits
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.transaction_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_insert
AFTER INSERT ON refund_links
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.refund_tx_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_update
AFTER UPDATE ON refund_links
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.refund_tx_id)
     OR id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.refund_tx_id);
END;
""",
    """
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_delete
AFTER DELETE ON refund_links
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.refund_tx_id);
END;
""",
)


def upgrade() -> None:
    """Version both sides of ownership changes, including direct SQL writes."""
    op.execute("ALTER TABLE users ADD COLUMN ledger_revision INTEGER NOT NULL DEFAULT 0")
    for statement in TRIGGERS:
        op.execute(statement)


def downgrade() -> None:
    """Remove only derived markers, never financial records."""
    for statement in TRIGGERS:
        op.execute("DROP TRIGGER " + statement.split()[5])
    op.execute("ALTER TABLE users DROP COLUMN ledger_revision")
