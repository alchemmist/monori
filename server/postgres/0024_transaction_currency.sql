ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
DO $preflight$
DECLARE foreign_rows BIGINT;
BEGIN
  SELECT COUNT(*) INTO foreign_rows
  FROM transactions t JOIN accounts a ON a.id = t.account_id
  WHERE UPPER(TRIM(a.currency)) NOT IN ('', 'RUB');
  IF foreign_rows > 0 THEN
    RAISE EXCEPTION USING ERRCODE = 'check_violation',
      MESSAGE = 'postgres 0024 found ' || foreign_rows
                || ' transaction(s) on accounts whose legacy currency label is not RUB',
      HINT = 'Before 0024 the label was ignored and every amount was reported in rubles;'
             || ' correct the labels or reprice the history (docs/currencies.md) first';
  END IF;
END
$preflight$;
ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE transactions ADD COLUMN base_amount BIGINT NOT NULL DEFAULT 0;
UPDATE accounts SET currency = COALESCE(NULLIF(UPPER(TRIM(currency)), ''), 'RUB');
UPDATE transactions SET currency = COALESCE(
    (SELECT a.currency FROM accounts a WHERE a.id = transactions.account_id), 'RUB'
), base_amount = amount;
ALTER TABLE transactions ADD CONSTRAINT tx_currency_not_blank CHECK (TRIM(currency) <> '');
CREATE TABLE exchange_rates (
    day TEXT NOT NULL,
    code TEXT NOT NULL,
    rub_per_unit DOUBLE PRECISION NOT NULL,
    source TEXT NOT NULL DEFAULT 'cbr',
    PRIMARY KEY (day, code)
);
CREATE INDEX idx_rates_code ON exchange_rates (code, day);
UPDATE transactions SET hash = ENCODE(SHA256(CONVERT_TO(
    account_id::TEXT || '|' || date || '|' || amount::TEXT || '|' || currency || '|'
    || COALESCE(description, ''), 'UTF8'
)), 'hex');
UPDATE alembic_version SET version_num = '0024' WHERE version_num = '0023';
