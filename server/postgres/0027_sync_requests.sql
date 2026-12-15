CREATE TABLE sync_requests (
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  connection_id BIGINT NOT NULL REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  request_key TEXT NOT NULL,
  request_plan TEXT NOT NULL,
  PRIMARY KEY (user_id, connection_id, request_key)
);
UPDATE alembic_version SET version_num = '0027'
WHERE version_num = '0026';
