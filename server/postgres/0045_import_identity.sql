ALTER TABLE transactions ADD COLUMN import_account_id BIGINT REFERENCES accounts (id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE transactions ADD COLUMN import_hash TEXT;
UPDATE transactions SET import_account_id = account_id, import_hash = hash WHERE source = 'import';
CREATE INDEX idx_tx_import_account ON transactions (import_account_id);
UPDATE alembic_version SET version_num = '0045' WHERE version_num = '0044';
