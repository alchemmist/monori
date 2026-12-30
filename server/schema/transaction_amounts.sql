BEGIN;
ALTER TABLE transactions ADD COLUMN base_amount INTEGER CHECK (
  base_amount IS NULL OR typeof(base_amount) = 'integer'
);
ALTER TABLE transactions ADD COLUMN actual_account_debit INTEGER CHECK (
  actual_account_debit IS NULL OR (
    typeof(actual_account_debit) = 'integer' AND actual_account_debit >= 0
  )
);
COMMIT;
