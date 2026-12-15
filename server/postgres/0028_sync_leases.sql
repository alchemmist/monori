CREATE TABLE sync_leases (
  connection_id BIGINT PRIMARY KEY REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  token TEXT NOT NULL,
  expires_at BIGINT NOT NULL
);
UPDATE alembic_version SET version_num = '0028'
WHERE version_num = '0027';
