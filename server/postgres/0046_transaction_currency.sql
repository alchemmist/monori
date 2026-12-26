DO $currency$
DECLARE foreign_rows BIGINT;
BEGIN
  LOCK TABLE accounts, transactions IN ACCESS EXCLUSIVE MODE;
  SELECT COUNT(*) INTO foreign_rows
  FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id
  WHERE UPPER(BTRIM(a.currency, E' \t\n\013\f\r')) NOT IN ('', 'RUB')
     OR UPPER(BTRIM(t.currency, E' \t\n\013\f\r')) NOT IN ('', 'RUB');
  IF foreign_rows > 0 THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = 'postgres 0046 found ' || foreign_rows
                || ' transaction(s) with a non-RUB account or transaction currency',
      HINT = 'Legacy amounts were reported in rubles. Verify statements and correct mistaken'
             || ' labels or export and reprice foreign history before retrying (docs/postgres-migration.md).';
  END IF;

  SET CONSTRAINTS transactions_import_account_id_fkey IMMEDIATE;
  ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
  ALTER TABLE transactions ADD COLUMN base_amount BIGINT NOT NULL DEFAULT 0;
  UPDATE accounts SET currency = COALESCE(NULLIF(UPPER(BTRIM(currency, E' \t\n\013\f\r')), ''), 'RUB');
  UPDATE transactions SET currency = 'RUB', base_amount = amount,
    import_hash = ENCODE(SHA256(CONVERT_TO(import_hash || '|RUB', 'UTF8')), 'hex'),
    hash = ENCODE(SHA256(CONVERT_TO(ENCODE(SHA256(CONVERT_TO(
        account_id::TEXT || '|' || date || '|' || amount::TEXT || '|'
        || COALESCE(description, ''), 'UTF8'
    )), 'hex') || '|RUB', 'UTF8')), 'hex');
  ALTER TABLE transactions ADD CONSTRAINT tx_currency_not_blank CHECK (currency ~ '[^[:space:]]');
  SET CONSTRAINTS transactions_import_account_id_fkey DEFERRED;
  CREATE TABLE exchange_rates (
      day TEXT NOT NULL,
      code TEXT NOT NULL,
      rub_per_unit DOUBLE PRECISION NOT NULL,
      source TEXT NOT NULL DEFAULT 'cbr',
      PRIMARY KEY (day, code)
  );
  CREATE INDEX idx_rates_code ON exchange_rates (code, day);
  UPDATE alembic_version SET version_num = '0046' WHERE version_num = '0045';
END
$currency$;
