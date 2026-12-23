ALTER TABLE accounts DROP CONSTRAINT accounts_type_check;
ALTER TABLE accounts ADD CONSTRAINT accounts_type_check
CHECK (type IN ('card', 'cash', 'savings', 'other', 'tracking'));
UPDATE alembic_version SET version_num = '0043' WHERE version_num = '0042';
