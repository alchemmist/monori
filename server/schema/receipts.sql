CREATE TABLE IF NOT EXISTS fns_receipts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  receipt_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  transaction_id INTEGER REFERENCES transactions (id) ON DELETE SET NULL,
  manual INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, receipt_id),
  UNIQUE (user_id, transaction_id)
);
