BEGIN;
CREATE TABLE IF NOT EXISTS financial_create_receipts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  result_id TEXT NOT NULL,
  PRIMARY KEY (user_id, idempotency_key)
);
COMMIT;
