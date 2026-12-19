CREATE FUNCTION monori_uuid7() RETURNS uuid LANGUAGE SQL VOLATILE AS $$
  SELECT (lpad(to_hex(floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint),12,'0')
          || '7' || substr(replace(gen_random_uuid()::text,'-',''),14))::uuid
$$;
ALTER TABLE category_group_types ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE category_groups ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE categories ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE accounts ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE bank_connections ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE import_batches ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE transactions ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE splits ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE users ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE activity_events ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
ALTER TABLE reconcile_events ADD COLUMN uid UUID UNIQUE NOT NULL DEFAULT monori_uuid7();
CREATE TABLE transaction_selections (
  id UUID PRIMARY KEY NOT NULL,
  user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  digest TEXT NOT NULL,
  size BIGINT NOT NULL,
  UNIQUE(user_id, digest)
);
CREATE TABLE transaction_selection_items (
  selection_id UUID NOT NULL REFERENCES transaction_selections(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  transaction_uid UUID NOT NULL REFERENCES transactions(uid) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  PRIMARY KEY(selection_id, transaction_uid)
);
CREATE INDEX idx_selection_transaction ON transaction_selection_items(transaction_uid);
UPDATE alembic_version SET version_num='0035' WHERE version_num='0034';
