ALTER TABLE sync_receipts ADD COLUMN generation TEXT;
CREATE TABLE sync_sources (
  account_id BIGINT PRIMARY KEY REFERENCES accounts (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  connection_id BIGINT NOT NULL REFERENCES bank_connections (
    id
  ) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  generation TEXT NOT NULL UNIQUE
);
CREATE INDEX idx_sync_sources_connection ON sync_sources (connection_id, user_id);
CREATE FUNCTION invalidate_account_id_source() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM sync_sources WHERE account_id = OLD.id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_account_id_source
AFTER UPDATE OF user_id, connection_id, bank_ref ON accounts
FOR EACH ROW WHEN (
  old.user_id IS DISTINCT FROM new.user_id
  OR old.connection_id IS DISTINCT FROM new.connection_id
  OR old.bank_ref IS DISTINCT FROM new.bank_ref
)
EXECUTE FUNCTION invalidate_account_id_source();
CREATE FUNCTION invalidate_connection_id_source() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM sync_sources WHERE connection_id = OLD.id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invalidate_connection_id_source
AFTER UPDATE OF user_id, bank, kind, credentials_encrypted ON bank_connections
FOR EACH ROW WHEN (
  old.user_id IS DISTINCT FROM new.user_id
  OR old.bank IS DISTINCT FROM new.bank
  OR old.kind IS DISTINCT FROM new.kind
  OR old.credentials_encrypted IS DISTINCT FROM new.credentials_encrypted
)
EXECUTE FUNCTION invalidate_connection_id_source();
UPDATE alembic_version SET version_num = '0026'
WHERE version_num = '0025';
