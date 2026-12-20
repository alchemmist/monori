ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE transactions ADD COLUMN card TEXT NOT NULL DEFAULT '';
UPDATE alembic_version SET version_num = '0038'
WHERE version_num = '0037';
