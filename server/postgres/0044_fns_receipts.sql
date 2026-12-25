CREATE TABLE IF NOT EXISTS fns_receipts (
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  receipt_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  transaction_id BIGINT REFERENCES transactions (id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
  manual BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, receipt_id),
  UNIQUE (user_id, transaction_id)
);
UPDATE alembic_version SET version_num = '0044' WHERE version_num = '0043';
