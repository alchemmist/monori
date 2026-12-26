-- Canonical monori schema: the full, current shape of the database.
-- Fresh databases are created from this file and stamped at the latest
-- alembic revision; existing databases reach the same shape by running
-- the migration chain in server/migrations/versions/.
-- All money amounts are integer kopecks.

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS category_group_types (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL UNIQUE,
  transaction_sign INTEGER NOT NULL CHECK (transaction_sign IN (-1, 1)),
  is_goal INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO category_group_types (id, type, transaction_sign, is_goal) VALUES
(1, 'income', 1, 0),
(2, 'expense', -1, 0),
(3, 'goal', -1, 1);

CREATE TABLE IF NOT EXISTS category_groups (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users (id),
  name TEXT NOT NULL,
  sort INTEGER NOT NULL,
  type_id INTEGER NOT NULL REFERENCES category_group_types (id),
  UNIQUE (user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_groups_user ON category_groups (user_id);

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY,
  group_id INTEGER NOT NULL REFERENCES category_groups (id),
  name TEXT NOT NULL,
  keywords TEXT NOT NULL DEFAULT '',
  sort INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  goal_target INTEGER,
  goal_status TEXT CHECK (goal_status IN ('active', 'achieved', 'archived')),
  goal_target_date TEXT
);
CREATE INDEX IF NOT EXISTS idx_categories_group ON categories (group_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_categories_group_name ON categories (group_id, name);

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users (id),
  name TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'other' CHECK (type IN ('card', 'cash', 'savings', 'other')),
  off_budget INTEGER NOT NULL DEFAULT 0 CHECK (off_budget IN (0, 1)),
  currency TEXT NOT NULL DEFAULT 'RUB',
  sort INTEGER NOT NULL DEFAULT 0,
  archived INTEGER NOT NULL DEFAULT 0,
  opening_balance INTEGER NOT NULL DEFAULT 0,   -- kopecks
  opening_date TEXT,
  icon TEXT NOT NULL DEFAULT 'wallet',
  color TEXT NOT NULL DEFAULT '#5b6472',
  icon_image TEXT,
  connection_id INTEGER REFERENCES bank_connections (id),
  bank_ref TEXT NOT NULL DEFAULT '',
  card_tails TEXT NOT NULL DEFAULT '', -- comma-separated card tails, e.g. '8181,2947'
  UNIQUE (user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts (user_id);
CREATE INDEX IF NOT EXISTS idx_accounts_connection ON accounts (connection_id);

CREATE TABLE IF NOT EXISTS bank_connections (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users (id),
  bank TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'disconnected'
  CHECK (status IN ('disconnected', 'connected', 'awaiting_sms', 'error')),
  credentials_encrypted BLOB,
  session_encrypted BLOB,
  last_sync TEXT,
  last_error TEXT,
  pending_account_id INTEGER REFERENCES accounts (id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conn_user ON bank_connections (user_id);

CREATE TABLE IF NOT EXISTS import_batches (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  connection_id INTEGER REFERENCES bank_connections (id) ON DELETE SET NULL,
  source TEXT NOT NULL,
  inserted INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_batch_account ON import_batches (account_id);

CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,                -- ISO-8601 datetime
  amount INTEGER NOT NULL,           -- signed kopecks; negative = expense
  description TEXT NOT NULL DEFAULT '',
  bank_category TEXT NOT NULL DEFAULT '',
  mcc TEXT NOT NULL DEFAULT '',
  category_id INTEGER REFERENCES categories (id) ON DELETE SET NULL,
  account_id INTEGER NOT NULL REFERENCES accounts (id),
  transfer_id TEXT,                  -- links the two rows of a transfer
  comment TEXT NOT NULL DEFAULT '',
  hash TEXT NOT NULL,                -- sha256(account_id|date|amount|description) for dedup
  source TEXT NOT NULL DEFAULT 'import',
  batch_id INTEGER REFERENCES import_batches (id) ON DELETE SET NULL,
  hidden INTEGER NOT NULL DEFAULT 0, -- excluded everywhere but kept for sync dedup
  currency TEXT NOT NULL DEFAULT '',
  card TEXT NOT NULL DEFAULT '',
  bank_operation TEXT,
  import_account_id INTEGER REFERENCES accounts (id) ON DELETE SET NULL,
  import_hash TEXT
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions (date);
CREATE INDEX IF NOT EXISTS idx_tx_import_account ON transactions (import_account_id);
CREATE INDEX IF NOT EXISTS idx_tx_hash ON transactions (hash);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions (category_id);
CREATE INDEX IF NOT EXISTS idx_tx_account ON transactions (account_id);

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
CREATE INDEX IF NOT EXISTS idx_recurring_user
ON recurring_transactions (user_id, active, next_date);

CREATE TABLE IF NOT EXISTS recurring_occurrences (
  recurring_id INTEGER NOT NULL REFERENCES recurring_transactions (id) ON DELETE CASCADE,
  due_date TEXT NOT NULL,
  transaction_id INTEGER REFERENCES transactions (id) ON DELETE SET NULL,
  reminder_pending INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (recurring_id, due_date),
  UNIQUE (transaction_id)
);

CREATE TABLE IF NOT EXISTS splits (
  id INTEGER PRIMARY KEY,
  transaction_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE RESTRICT,
  amount INTEGER NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  sort INTEGER NOT NULL DEFAULT 0,
  UNIQUE (transaction_id, sort)
);
CREATE INDEX IF NOT EXISTS idx_splits_transaction ON splits (transaction_id);
CREATE INDEX IF NOT EXISTS idx_splits_category ON splits (category_id);

-- A purchase can have several partial refunds, while each positive transaction
-- can refund only one purchase. Amount and ownership constraints are enforced by
-- the API because they depend on both transaction rows and existing links.
CREATE TABLE IF NOT EXISTS refund_links (
  refund_tx_id INTEGER PRIMARY KEY REFERENCES transactions (id) ON DELETE CASCADE,
  original_tx_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
  CHECK (refund_tx_id <> original_tx_id)
);
CREATE INDEX IF NOT EXISTS idx_refund_links_original ON refund_links (original_tx_id);

-- A transfer is the entity two transactions are merged into; the rows themselves
-- stay untouched so a re-sync still recognizes them and cannot duplicate them.
-- UNIQUE on both legs is what guarantees a transfer has exactly two of them and
-- that a transaction belongs to at most one transfer.
CREATE TABLE IF NOT EXISTS transfers (
  id TEXT PRIMARY KEY,
  user_id INTEGER REFERENCES users (id),
  out_tx_id INTEGER NOT NULL UNIQUE REFERENCES transactions (id) ON DELETE CASCADE,
  in_tx_id INTEGER NOT NULL UNIQUE REFERENCES transactions (id) ON DELETE CASCADE,
  origin TEXT NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'matched')),
  out_category_id INTEGER,           -- categories the legs carried before merging,
  in_category_id INTEGER,            -- restored when the transfer is split again
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transfers_user ON transfers (user_id);

-- pairs the user rejected, so auto-detection stops offering them forever
CREATE TABLE IF NOT EXISTS transfer_rejections (
  out_tx_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
  in_tx_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
  PRIMARY KEY (out_tx_id, in_tx_id)
);

CREATE TABLE IF NOT EXISTS budgets (
  category_id INTEGER NOT NULL REFERENCES categories (id) ON DELETE CASCADE,
  year INTEGER NOT NULL,
  month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
  amount INTEGER NOT NULL,           -- kopecks
  PRIMARY KEY (category_id, year, month)
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  email_canonical TEXT NOT NULL DEFAULT '',   -- aliasing-collapsed key, one per mailbox
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0,
  last_login TEXT,
  -- where an import lands rows whose account cannot be told from the file
  -- (no card number anywhere); empty means the user assigns them by hand
  default_account_id INTEGER REFERENCES accounts (id),
  ledger_revision INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_canonical ON users (email_canonical);

-- email_canonical defaults to '' only so ALTER TABLE ADD COLUMN can backfill
-- legacy rows; a blank value can never authenticate (login resolves by it) and
-- would collide on the unique index, so reject any insert or update that blanks it
CREATE TRIGGER IF NOT EXISTS users_email_canonical_not_blank
BEFORE INSERT ON users WHEN new.email_canonical = ''
BEGIN
SELECT RAISE(ABORT, 'email_canonical must not be blank');
END;

CREATE TRIGGER IF NOT EXISTS users_email_canonical_not_blank_upd
BEFORE UPDATE ON users WHEN new.email_canonical = ''
BEGIN
SELECT RAISE(ABORT, 'email_canonical must not be blank');
END;

CREATE TABLE IF NOT EXISTS activity_events (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL,
  detail TEXT                        -- free-form payload, e.g. the SQL executed
);
CREATE INDEX IF NOT EXISTS idx_activity_user ON activity_events (user_id);
CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_events (created_at);

CREATE TABLE IF NOT EXISTS feature_usage (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  feature TEXT NOT NULL,
  day TEXT NOT NULL,                 -- ISO date, UTC
  count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, feature, day)
);
CREATE INDEX IF NOT EXISTS idx_usage_day ON feature_usage (day);

CREATE TABLE IF NOT EXISTS oidc_identities (
  issuer TEXT NOT NULL,
  subject TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  PRIMARY KEY (issuer, subject)
);
CREATE INDEX IF NOT EXISTS idx_oidc_identities_user_id ON oidc_identities (user_id);

CREATE TABLE IF NOT EXISTS reconcile_events (
  id INTEGER PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  actual_balance INTEGER NOT NULL,
  computed_balance INTEGER NOT NULL,
  delta INTEGER NOT NULL CHECK (delta = actual_balance - computed_balance),
  adjustment_tx_id INTEGER UNIQUE REFERENCES transactions (id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_reconcile_events_account ON reconcile_events (account_id, id DESC);

CREATE TABLE IF NOT EXISTS sync_coverage (
  batch_id INTEGER PRIMARY KEY REFERENCES import_batches (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  start_day TEXT NOT NULL,
  end_day TEXT NOT NULL CHECK (start_day <= end_day),
  snapshot_at TEXT NOT NULL,
  evidence TEXT NOT NULL CHECK (evidence IN ('export', 'empty', 'crossed_start', 'history_end'))
);
CREATE INDEX IF NOT EXISTS idx_sync_coverage_source
ON sync_coverage (user_id, connection_id, account_id, start_day, end_day);
CREATE TRIGGER IF NOT EXISTS invalidate_account_id_coverage
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
WHEN old.user_id IS NOT new.user_id
OR old.connection_id IS NOT new.connection_id
OR old.bank_ref IS NOT new.bank_ref
BEGIN
DELETE FROM sync_coverage
WHERE account_id = old.id;
END;
CREATE TRIGGER IF NOT EXISTS invalidate_connection_id_coverage
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
WHEN old.user_id IS NOT new.user_id
OR old.bank IS NOT new.bank
OR old.kind IS NOT new.kind
OR old.credentials_encrypted IS NOT new.credentials_encrypted
BEGIN
DELETE FROM sync_coverage
WHERE connection_id = old.id;
END;

CREATE TABLE IF NOT EXISTS sync_receipts (
  attempt_id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  snapshot_at TEXT NOT NULL,
  summary TEXT NOT NULL,
  generation TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_receipts_source ON sync_receipts (
  user_id, connection_id, account_id
);
CREATE TABLE IF NOT EXISTS sync_receipt_batches (
  batch_id INTEGER PRIMARY KEY REFERENCES import_batches (id) ON DELETE CASCADE,
  attempt_id TEXT NOT NULL REFERENCES sync_receipts (attempt_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sync_receipt_batches_attempt ON sync_receipt_batches (attempt_id);

CREATE TABLE IF NOT EXISTS sync_sources (
  account_id INTEGER PRIMARY KEY REFERENCES accounts (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  generation TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_sync_sources_connection ON sync_sources (connection_id, user_id);
CREATE TRIGGER IF NOT EXISTS invalidate_account_id_source
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
WHEN old.user_id IS NOT new.user_id
OR old.connection_id IS NOT new.connection_id
OR old.bank_ref IS NOT new.bank_ref
BEGIN
DELETE FROM sync_sources
WHERE account_id = old.id;
END;
CREATE TRIGGER IF NOT EXISTS invalidate_connection_id_source
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
WHEN old.user_id IS NOT new.user_id
OR old.bank IS NOT new.bank
OR old.kind IS NOT new.kind
OR old.credentials_encrypted IS NOT new.credentials_encrypted
BEGIN
DELETE FROM sync_sources
WHERE connection_id = old.id;
END;

CREATE TABLE IF NOT EXISTS sync_requests (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  connection_id INTEGER NOT NULL REFERENCES bank_connections (id) ON DELETE CASCADE,
  request_key TEXT NOT NULL,
  request_plan TEXT NOT NULL,
  PRIMARY KEY (user_id, connection_id, request_key)
);

CREATE TABLE IF NOT EXISTS sync_leases (
  connection_id INTEGER PRIMARY KEY REFERENCES bank_connections (id) ON DELETE CASCADE,
  token TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
  run_id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL,
  connection_id INTEGER NOT NULL,
  request_key TEXT NOT NULL,
  lease_token TEXT NOT NULL UNIQUE,
  stage TEXT NOT NULL,
  source_count INTEGER NOT NULL,
  committed_sources INTEGER NOT NULL,
  inserted INTEGER NOT NULL,
  skipped INTEGER NOT NULL,
  ordinal INTEGER NOT NULL,
  window_progress TEXT,
  UNIQUE (user_id, connection_id, request_key),
  FOREIGN KEY (user_id, connection_id, request_key)
  REFERENCES sync_requests (user_id, connection_id, request_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sync_schedules (
  connection_id INTEGER PRIMARY KEY REFERENCES bank_connections (id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  bindings TEXT NOT NULL,
  timezone TEXT NOT NULL,
  hours INTEGER NOT NULL CHECK (hours IN (6, 12, 24)),
  next_at INTEGER NOT NULL,
  slot_key TEXT NOT NULL UNIQUE,
  outcome TEXT NOT NULL,
  enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
  retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 3)
);

CREATE TRIGGER IF NOT EXISTS transactions_sign_insert
BEFORE INSERT ON transactions
WHEN new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE
  WHEN
    new.amount < 0
    OR EXISTS (
      SELECT 1 FROM refund_links
      WHERE refund_links.refund_tx_id = new.id
    )
    THEN -1
  ELSE 1
END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS transactions_sign_update
BEFORE UPDATE OF category_id, amount ON transactions
WHEN (new.category_id IS NOT old.category_id OR new.amount <> old.amount)
AND new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE
  WHEN
    new.amount < 0
    OR EXISTS (
      SELECT 1 FROM refund_links
      WHERE refund_links.refund_tx_id = new.id
    )
    THEN -1
  ELSE 1
END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS splits_sign_insert
BEFORE INSERT ON splits
WHEN new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE WHEN new.amount < 0 THEN -1 ELSE 1 END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS splits_sign_update
BEFORE UPDATE OF category_id, amount ON splits
WHEN (new.category_id IS NOT old.category_id OR new.amount <> old.amount)
AND new.amount <> 0 AND (
  SELECT gt.transaction_sign FROM categories AS c
  INNER JOIN category_groups AS g ON c.group_id = g.id
  INNER JOIN category_group_types AS gt ON g.type_id = gt.id
  WHERE c.id = new.category_id
)
<> CASE WHEN new.amount < 0 THEN -1 ELSE 1 END
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS categories_sign
BEFORE UPDATE OF group_id ON categories
WHEN (
  SELECT t.transaction_sign FROM category_group_types AS t INNER JOIN category_groups AS g
    ON t.id = g.type_id
  WHERE g.id = old.group_id
)
<> (
  SELECT t.transaction_sign FROM category_group_types AS t INNER JOIN category_groups AS g
    ON t.id = g.type_id
  WHERE g.id = new.group_id
)
AND (
  EXISTS (
    SELECT 1 FROM transactions
    WHERE transactions.category_id = old.id
  )
  OR EXISTS (
    SELECT 1 FROM splits
    WHERE splits.category_id = old.id
  )
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS groups_sign
BEFORE UPDATE OF type_id ON category_groups
WHEN (
  SELECT category_group_types.transaction_sign FROM category_group_types
  WHERE category_group_types.id = old.type_id
)
<> (
  SELECT category_group_types.transaction_sign FROM category_group_types
  WHERE category_group_types.id = new.type_id
)
AND EXISTS (
  SELECT 1
  FROM categories AS c
  WHERE
    c.group_id = old.id
    AND (
      EXISTS (
        SELECT 1 FROM transactions
        WHERE transactions.category_id = c.id
      )
      OR EXISTS (
        SELECT 1 FROM splits
        WHERE splits.category_id = c.id
      )
    )
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS recurring_category_sign
BEFORE UPDATE OF group_id ON categories
WHEN EXISTS (
  SELECT 1 FROM recurring_transactions AS r
  INNER JOIN category_groups AS g ON g.id = new.group_id
  INNER JOIN category_group_types AS t ON g.type_id = t.id
  WHERE r.category_id = old.id AND (r.amount < 0) <> (t.transaction_sign < 0)
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS recurring_group_sign
BEFORE UPDATE OF type_id ON category_groups
WHEN EXISTS (
  SELECT 1 FROM recurring_transactions AS r
  INNER JOIN categories AS c ON r.category_id = c.id
  INNER JOIN category_group_types AS t ON t.id = new.type_id
  WHERE c.group_id = old.id AND (r.amount < 0) <> (t.transaction_sign < 0)
)
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS types_sign
BEFORE UPDATE OF transaction_sign ON category_group_types
WHEN new.transaction_sign <> old.transaction_sign
BEGIN
SELECT RAISE(ABORT, 'category sign mismatch');
END;

CREATE TRIGGER IF NOT EXISTS inherit_refund_insert
AFTER INSERT ON refund_links
BEGIN
UPDATE transactions SET
  category_id = (
    SELECT transactions.category_id FROM transactions
    WHERE transactions.id = new.original_tx_id
  )
WHERE id = new.refund_tx_id;
END;

CREATE TRIGGER IF NOT EXISTS inherit_refund_update
AFTER UPDATE ON refund_links
BEGIN
UPDATE transactions SET category_id = NULL
WHERE id = old.refund_tx_id;
UPDATE transactions SET
  category_id = (
    SELECT transactions.category_id FROM transactions
    WHERE transactions.id = new.original_tx_id
  )
WHERE id = new.refund_tx_id;
END;

CREATE TRIGGER IF NOT EXISTS clear_refund_category
AFTER DELETE ON refund_links
BEGIN
UPDATE transactions SET category_id = NULL
WHERE id = old.refund_tx_id;
END;

CREATE TABLE mcp_tokens (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  digest TEXT NOT NULL UNIQUE
);

ALTER TABLE category_group_types ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE category_group_types SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_category_group_types_uid ON category_group_types(uid);
CREATE TRIGGER category_group_types_assign_uid AFTER INSERT ON category_group_types
WHEN NEW.uid = '' BEGIN
  UPDATE category_group_types SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE category_groups ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE category_groups SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_category_groups_uid ON category_groups(uid);
CREATE TRIGGER category_groups_assign_uid AFTER INSERT ON category_groups
WHEN NEW.uid = '' BEGIN
  UPDATE category_groups SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE categories ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE categories SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_categories_uid ON categories(uid);
CREATE TRIGGER categories_assign_uid AFTER INSERT ON categories
WHEN NEW.uid = '' BEGIN
  UPDATE categories SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE accounts ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE accounts SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_accounts_uid ON accounts(uid);
CREATE TRIGGER accounts_assign_uid AFTER INSERT ON accounts
WHEN NEW.uid = '' BEGIN
  UPDATE accounts SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE bank_connections ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE bank_connections SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_bank_connections_uid ON bank_connections(uid);
CREATE TRIGGER bank_connections_assign_uid AFTER INSERT ON bank_connections
WHEN NEW.uid = '' BEGIN
  UPDATE bank_connections SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE import_batches ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE import_batches SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_import_batches_uid ON import_batches(uid);
CREATE TRIGGER import_batches_assign_uid AFTER INSERT ON import_batches
WHEN NEW.uid = '' BEGIN
  UPDATE import_batches SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE transactions ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE transactions SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_transactions_uid ON transactions(uid);
CREATE TRIGGER transactions_assign_uid AFTER INSERT ON transactions
WHEN NEW.uid = '' BEGIN
  UPDATE transactions SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE splits ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE splits SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_splits_uid ON splits(uid);
CREATE TRIGGER splits_assign_uid AFTER INSERT ON splits
WHEN NEW.uid = '' BEGIN
  UPDATE splits SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE users ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE users SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_users_uid ON users(uid);
CREATE TRIGGER users_assign_uid AFTER INSERT ON users
WHEN NEW.uid = '' BEGIN
  UPDATE users SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE activity_events ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE activity_events SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_activity_events_uid ON activity_events(uid);
CREATE TRIGGER activity_events_assign_uid AFTER INSERT ON activity_events
WHEN NEW.uid = '' BEGIN
  UPDATE activity_events SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
ALTER TABLE reconcile_events ADD COLUMN uid TEXT NOT NULL DEFAULT '';
UPDATE reconcile_events SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))));
CREATE UNIQUE INDEX idx_reconcile_events_uid ON reconcile_events(uid);
CREATE TRIGGER reconcile_events_assign_uid AFTER INSERT ON reconcile_events
WHEN NEW.uid = '' BEGIN
  UPDATE reconcile_events SET uid=lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6)))) WHERE id=NEW.id;
END;
CREATE TABLE transaction_selections (
  id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  digest TEXT NOT NULL,
  size INTEGER NOT NULL,
  UNIQUE(user_id, digest)
);
CREATE TABLE transaction_selection_items (
  selection_id TEXT NOT NULL REFERENCES transaction_selections(id) ON DELETE CASCADE,
  transaction_uid TEXT NOT NULL REFERENCES transactions(uid) ON DELETE CASCADE,
  PRIMARY KEY(selection_id, transaction_uid)
);
CREATE INDEX idx_selection_transaction ON transaction_selection_items(transaction_uid);
ALTER TABLE refund_links ADD COLUMN part_uid TEXT REFERENCES splits(uid) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX idx_refund_part ON refund_links(part_uid);
CREATE TABLE IF NOT EXISTS transaction_rules (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS announcements (
  id TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  message TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  sender INTEGER REFERENCES users (id) ON DELETE SET NULL,
  recipients INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS announcement_inbox (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  announcement_id TEXT NOT NULL REFERENCES announcements (id) ON DELETE CASCADE,
  is_read INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, announcement_id)
);

CREATE TABLE IF NOT EXISTS dashboard_layouts (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fns_receipts (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  receipt_id TEXT NOT NULL,
  metadata TEXT NOT NULL,
  transaction_id INTEGER REFERENCES transactions (id) ON DELETE SET NULL,
  manual INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, receipt_id),
  UNIQUE (user_id, transaction_id)
);

CREATE TRIGGER IF NOT EXISTS ledger_accounts_insert
AFTER INSERT ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_accounts_update
AFTER UPDATE ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_accounts_delete
AFTER DELETE ON accounts
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_insert
AFTER INSERT ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_update
AFTER UPDATE ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_bank_connections_delete
AFTER DELETE ON bank_connections
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_insert
AFTER INSERT ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_update
AFTER UPDATE ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_category_groups_delete
AFTER DELETE ON category_groups
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_insert
AFTER INSERT ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_update
AFTER UPDATE ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id
     OR id = NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_transfers_delete
AFTER DELETE ON transfers
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = OLD.user_id;
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_insert
AFTER INSERT ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = NEW.group_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_update
AFTER UPDATE ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = OLD.group_id)
     OR id = (SELECT g.user_id FROM category_groups g WHERE g.id = NEW.group_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_categories_delete
AFTER DELETE ON categories
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM category_groups g WHERE g.id = OLD.group_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_budgets_insert
AFTER INSERT ON budgets
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = NEW.category_id);
END;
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
CREATE TRIGGER IF NOT EXISTS ledger_budgets_delete
AFTER DELETE ON budgets
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT g.user_id FROM categories c
    JOIN category_groups g ON g.id = c.group_id
    WHERE c.id = OLD.category_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_insert
AFTER INSERT ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = NEW.account_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_update
AFTER UPDATE ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = OLD.account_id)
     OR id = (SELECT a.user_id FROM accounts a
    WHERE a.id = NEW.account_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_transactions_delete
AFTER DELETE ON transactions
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM accounts a
    WHERE a.id = OLD.account_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_splits_insert
AFTER INSERT ON splits
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.transaction_id);
END;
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
CREATE TRIGGER IF NOT EXISTS ledger_splits_delete
AFTER DELETE ON splits
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.transaction_id);
END;
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_insert
AFTER INSERT ON refund_links
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = NEW.refund_tx_id);
END;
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
CREATE TRIGGER IF NOT EXISTS ledger_refund_links_delete
AFTER DELETE ON refund_links
BEGIN
  UPDATE users SET ledger_revision = ledger_revision + 1
  WHERE id = (SELECT a.user_id FROM transactions t
    JOIN accounts a ON a.id = t.account_id
    WHERE t.id = OLD.refund_tx_id);
END;
