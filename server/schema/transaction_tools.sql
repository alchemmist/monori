CREATE TABLE transaction_selections (
  id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  digest TEXT NOT NULL,
  size INTEGER NOT NULL,
  UNIQUE (user_id, digest)
);
CREATE TABLE transaction_selection_items (
  selection_id TEXT NOT NULL REFERENCES transaction_selections (id) ON DELETE CASCADE,
  transaction_uid TEXT NOT NULL REFERENCES transactions (uid) ON DELETE CASCADE,
  PRIMARY KEY (selection_id, transaction_uid)
);
CREATE INDEX idx_selection_transaction ON transaction_selection_items (transaction_uid);
ALTER TABLE refund_links ADD COLUMN part_uid TEXT REFERENCES splits (
  uid
) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX idx_refund_part ON refund_links (part_uid);
CREATE TABLE IF NOT EXISTS transaction_rules (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);
