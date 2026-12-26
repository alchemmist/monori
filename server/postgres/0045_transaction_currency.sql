DO $currency$
DECLARE foreign_rows BIGINT;
BEGIN
  LOCK TABLE accounts, transactions IN ACCESS EXCLUSIVE MODE;
  SELECT COUNT(*) INTO foreign_rows
  FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id
  WHERE UPPER(TRIM(a.currency)) NOT IN ('', 'RUB')
     OR UPPER(TRIM(t.currency)) NOT IN ('', 'RUB');
  IF foreign_rows > 0 THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = 'postgres 0045 found ' || foreign_rows
                || ' transaction(s) with a non-RUB account or transaction currency',
      HINT = 'Legacy amounts were reported in rubles. Verify statements and correct mistaken'
             || ' labels or export and reprice foreign history before retrying (docs/postgres-migration.md).';
  END IF;

  ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
  ALTER TABLE transactions ADD COLUMN base_amount BIGINT NOT NULL DEFAULT 0;
  UPDATE accounts SET currency = COALESCE(NULLIF(UPPER(TRIM(currency)), ''), 'RUB');
  UPDATE transactions SET currency = 'RUB', base_amount = amount, hash = ENCODE(SHA256(CONVERT_TO(
      account_id::TEXT || '|' || date || '|' || amount::TEXT || '|RUB|'
      || COALESCE(description, ''), 'UTF8'
  )), 'hex');
  ALTER TABLE transactions ADD CONSTRAINT tx_currency_not_blank CHECK (TRIM(currency) <> '');
  CREATE TABLE exchange_rates (
      day TEXT NOT NULL,
      code TEXT NOT NULL,
      rub_per_unit DOUBLE PRECISION NOT NULL,
      source TEXT NOT NULL DEFAULT 'cbr',
      PRIMARY KEY (day, code)
  );
  CREATE INDEX idx_rates_code ON exchange_rates (code, day);
  UPDATE alembic_version SET version_num = '0045' WHERE version_num = '0044';
END
$currency$;
