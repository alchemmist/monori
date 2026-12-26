CREATE TABLE sync_receipts (
  attempt_id TEXT PRIMARY KEY NOT NULL,
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  connection_id BIGINT NOT NULL REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  account_id BIGINT NOT NULL REFERENCES accounts (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  snapshot_at TEXT NOT NULL,
  summary TEXT NOT NULL
);
CREATE INDEX idx_sync_receipts_source ON sync_receipts (user_id, connection_id, account_id);
CREATE TABLE sync_receipt_batches (
  batch_id BIGINT PRIMARY KEY REFERENCES import_batches (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  attempt_id TEXT NOT NULL REFERENCES sync_receipts (
    attempt_id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX idx_sync_receipt_batches_attempt ON sync_receipt_batches (attempt_id);
UPDATE alembic_version SET version_num = '0025'
WHERE version_num = '0024';
