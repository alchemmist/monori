CREATE TRIGGER IF NOT EXISTS ledger_accounts_insert
AFTER INSERT ON accounts
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_accounts_update
AFTER UPDATE ON accounts
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE
  id = old.user_id
  OR id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_accounts_delete
AFTER DELETE ON accounts
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = old.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_insert
AFTER INSERT ON bank_connections
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_update
AFTER UPDATE ON bank_connections
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE
  id = old.user_id
  OR id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_delete
AFTER DELETE ON bank_connections
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = old.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_insert
AFTER INSERT ON category_groups
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_update
AFTER UPDATE ON category_groups
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE
  id = old.user_id
  OR id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_delete
AFTER DELETE ON category_groups
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = old.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_insert
AFTER INSERT ON transfers
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_update
AFTER UPDATE ON transfers
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE
  id = old.user_id
  OR id = new.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_delete
AFTER DELETE ON transfers
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = old.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_insert
AFTER INSERT ON categories
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT g.user_id FROM category_groups AS g
  WHERE g.id = new.group_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_update
AFTER UPDATE ON categories
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE
  id = (
    SELECT g.user_id FROM category_groups AS g
    WHERE g.id = old.group_id
  )
  OR id = (
    SELECT g.user_id FROM category_groups AS g
    WHERE g.id = new.group_id
  );
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_delete
AFTER DELETE ON categories
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT g.user_id FROM category_groups AS g
  WHERE g.id = old.group_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_budgets_insert
AFTER INSERT ON budgets
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT g.user_id FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  WHERE c.id = new.category_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_budgets_update
AFTER UPDATE ON budgets
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT g.user_id FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  WHERE c.id = old.category_id
)
OR id = (
  SELECT g.user_id FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  WHERE c.id = new.category_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_budgets_delete
AFTER DELETE ON budgets
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT g.user_id FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  WHERE c.id = old.category_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_insert
AFTER INSERT ON transactions
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM accounts AS a
  WHERE a.id = new.account_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_update
AFTER UPDATE ON transactions
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM accounts AS a
  WHERE a.id = old.account_id
)
OR id = (
  SELECT a.user_id FROM accounts AS a
  WHERE a.id = new.account_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_delete
AFTER DELETE ON transactions
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM accounts AS a
  WHERE a.id = old.account_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_splits_insert
AFTER INSERT ON splits
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = new.transaction_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_splits_update
AFTER UPDATE ON splits
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = old.transaction_id
)
OR id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = new.transaction_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_splits_delete
AFTER DELETE ON splits
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = old.transaction_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_insert
AFTER INSERT ON refund_links
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = new.refund_tx_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_update
AFTER UPDATE ON refund_links
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = old.refund_tx_id
)
OR id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = new.refund_tx_id
);
END;
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_delete
AFTER DELETE ON refund_links
BEGIN
UPDATE users SET ledger_revision = ledger_revision + 1
WHERE id = (
  SELECT a.user_id FROM transactions AS t
  INNER JOIN accounts AS a ON t.account_id = a.id
  WHERE t.id = old.refund_tx_id
);
END;
