CREATE TABLE sync_runs (
  run_id TEXT PRIMARY KEY NOT NULL,
  user_id BIGINT NOT NULL,
  connection_id BIGINT NOT NULL,
  request_key TEXT NOT NULL,
  lease_token TEXT NOT NULL UNIQUE,
  stage TEXT NOT NULL,
  source_count BIGINT NOT NULL,
  committed_sources BIGINT NOT NULL,
  inserted BIGINT NOT NULL,
  skipped BIGINT NOT NULL,
  ordinal BIGINT NOT NULL,
  UNIQUE (user_id, connection_id, request_key),
  FOREIGN KEY (user_id, connection_id, request_key)
  REFERENCES sync_requests (
    user_id, connection_id, request_key
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
);
UPDATE alembic_version SET version_num = '0029'
WHERE version_num = '0028';
