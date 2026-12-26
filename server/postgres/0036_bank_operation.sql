ALTER TABLE transactions ADD COLUMN bank_operation TEXT;
UPDATE alembic_version SET version_num = '0036'
WHERE version_num = '0035';
