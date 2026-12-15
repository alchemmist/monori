CREATE TABLE sync_schedules (
  connection_id BIGINT PRIMARY KEY REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  bindings TEXT NOT NULL,
  timezone TEXT NOT NULL,
  hours BIGINT NOT NULL CHECK (hours IN (6, 12, 24)),
  next_at BIGINT NOT NULL,
  slot_key TEXT NOT NULL UNIQUE,
  outcome TEXT NOT NULL,
  enabled BIGINT NOT NULL CHECK (enabled IN (0, 1))
);
UPDATE alembic_version SET version_num = '0031'
WHERE version_num = '0030';
