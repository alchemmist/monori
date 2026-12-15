CREATE TABLE sync_coverage (
  batch_id BIGINT PRIMARY KEY REFERENCES import_batches (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  connection_id BIGINT NOT NULL REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  account_id BIGINT NOT NULL REFERENCES accounts (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  start_day TEXT NOT NULL,
  end_day TEXT NOT NULL CHECK (start_day <= end_day),
  snapshot_at TEXT NOT NULL,
  evidence TEXT NOT NULL CHECK (evidence IN ('export', 'empty', 'crossed_start', 'history_end'))
);
CREATE INDEX idx_sync_coverage_source
ON sync_coverage (user_id, connection_id, account_id, start_day, end_day);
CREATE FUNCTION invalidate_account_id_coverage() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM sync_coverage WHERE account_id = OLD.id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_account_id_coverage
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
FOR EACH ROW WHEN (
  old.user_id IS DISTINCT FROM new.user_id
  OR old.connection_id IS DISTINCT FROM new.connection_id
  OR old.bank_ref IS DISTINCT FROM new.bank_ref
)
EXECUTE FUNCTION invalidate_account_id_coverage();
CREATE FUNCTION invalidate_connection_id_coverage() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM sync_coverage WHERE connection_id = OLD.id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_connection_id_coverage
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
FOR EACH ROW WHEN (
  old.user_id IS DISTINCT FROM new.user_id
  OR old.bank IS DISTINCT FROM new.bank
  OR old.kind IS DISTINCT FROM new.kind
  OR old.credentials_encrypted IS DISTINCT FROM new.credentials_encrypted
)
EXECUTE FUNCTION invalidate_connection_id_coverage();
UPDATE alembic_version SET version_num = '0024'
WHERE version_num = '0023';
