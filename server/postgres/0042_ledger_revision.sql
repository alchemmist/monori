ALTER TABLE users ADD COLUMN ledger_revision BIGINT NOT NULL DEFAULT 0;

-- A revision is an opaque change marker, not a row count. Transition tables
-- coalesce bulk writes. Updates invalidate both old and new owners.
CREATE FUNCTION advance_ledger_user_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT r.user_id FROM changed r);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_accounts_insert_new AFTER INSERT ON accounts
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_accounts_update_old AFTER UPDATE ON accounts
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_accounts_update_new AFTER UPDATE ON accounts
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_accounts_delete_old AFTER DELETE ON accounts
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_bank_connections_insert_new AFTER INSERT ON bank_connections
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_bank_connections_update_old AFTER UPDATE ON bank_connections
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_bank_connections_update_new AFTER UPDATE ON bank_connections
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_bank_connections_delete_old AFTER DELETE ON bank_connections
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_category_groups_insert_new AFTER INSERT ON category_groups
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_category_groups_update_old AFTER UPDATE ON category_groups
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_category_groups_update_new AFTER UPDATE ON category_groups
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_category_groups_delete_old AFTER DELETE ON category_groups
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_transfers_insert_new AFTER INSERT ON transfers
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_transfers_update_old AFTER UPDATE ON transfers
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_transfers_update_new AFTER UPDATE ON transfers
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE TRIGGER ledger_transfers_delete_old AFTER DELETE ON transfers
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_user_id();
CREATE FUNCTION advance_ledger_group_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT g.user_id FROM changed r JOIN category_groups g ON g.id = r.group_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_categories_insert_new AFTER INSERT ON categories
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_group_id();
CREATE TRIGGER ledger_categories_update_old AFTER UPDATE ON categories
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_group_id();
CREATE TRIGGER ledger_categories_update_new AFTER UPDATE ON categories
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_group_id();
CREATE TRIGGER ledger_categories_delete_old AFTER DELETE ON categories
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_group_id();
CREATE FUNCTION advance_ledger_category_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT g.user_id FROM changed r JOIN categories c ON c.id = r.category_id JOIN category_groups g ON g.id = c.group_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_budgets_insert_new AFTER INSERT ON budgets
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_category_id();
CREATE TRIGGER ledger_budgets_update_old AFTER UPDATE ON budgets
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_category_id();
CREATE TRIGGER ledger_budgets_update_new AFTER UPDATE ON budgets
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_category_id();
CREATE TRIGGER ledger_budgets_delete_old AFTER DELETE ON budgets
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_category_id();
CREATE FUNCTION advance_ledger_account_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT a.user_id FROM changed r JOIN accounts a ON a.id = r.account_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_transactions_insert_new AFTER INSERT ON transactions
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_account_id();
CREATE TRIGGER ledger_transactions_update_old AFTER UPDATE ON transactions
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_account_id();
CREATE TRIGGER ledger_transactions_update_new AFTER UPDATE ON transactions
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_account_id();
CREATE TRIGGER ledger_transactions_delete_old AFTER DELETE ON transactions
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_account_id();
CREATE FUNCTION advance_ledger_transaction_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT a.user_id FROM changed r JOIN transactions t ON t.id = r.transaction_id JOIN accounts a ON a.id = t.account_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_splits_insert_new AFTER INSERT ON splits
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_transaction_id();
CREATE TRIGGER ledger_splits_update_old AFTER UPDATE ON splits
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_transaction_id();
CREATE TRIGGER ledger_splits_update_new AFTER UPDATE ON splits
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_transaction_id();
CREATE TRIGGER ledger_splits_delete_old AFTER DELETE ON splits
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_transaction_id();
CREATE FUNCTION advance_ledger_refund_tx_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE users SET ledger_revision = ledger_revision + 1
    WHERE id IN (SELECT a.user_id FROM changed r JOIN transactions t ON t.id = r.refund_tx_id JOIN accounts a ON a.id = t.account_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER ledger_refund_links_insert_new AFTER INSERT ON refund_links
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_refund_tx_id();
CREATE TRIGGER ledger_refund_links_update_old AFTER UPDATE ON refund_links
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_refund_tx_id();
CREATE TRIGGER ledger_refund_links_update_new AFTER UPDATE ON refund_links
REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_refund_tx_id();
CREATE TRIGGER ledger_refund_links_delete_old AFTER DELETE ON refund_links
REFERENCING OLD TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION advance_ledger_refund_tx_id();
UPDATE alembic_version SET version_num = '0042' WHERE version_num = '0041';
