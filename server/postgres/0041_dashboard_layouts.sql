CREATE TABLE IF NOT EXISTS dashboard_layouts (
  user_id BIGINT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);
UPDATE alembic_version SET version_num = '0041' WHERE version_num = '0040';
