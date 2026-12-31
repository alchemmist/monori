BEGIN;
CREATE TABLE IF NOT EXISTS push_devices (
  registration TEXT NOT NULL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  installation TEXT NOT NULL,
  environment TEXT NOT NULL,
  topic TEXT NOT NULL,
  digest TEXT NOT NULL UNIQUE,
  encrypted TEXT NOT NULL,
  UNIQUE (user_id, installation)
);
CREATE TABLE IF NOT EXISTS push_outbox (
  registration TEXT NOT NULL REFERENCES push_devices (registration) ON DELETE CASCADE,
  event TEXT NOT NULL,
  batch TEXT NOT NULL,
  attempts INTEGER NOT NULL,
  available INTEGER NOT NULL,
  expires INTEGER NOT NULL,
  PRIMARY KEY (registration, event)
);
CREATE INDEX IF NOT EXISTS idx_push_available ON push_outbox (available);
COMMIT;
