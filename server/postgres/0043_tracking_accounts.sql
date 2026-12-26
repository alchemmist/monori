ALTER TABLE accounts ADD COLUMN off_budget INTEGER NOT NULL DEFAULT 0 CHECK (off_budget IN (0, 1));
UPDATE alembic_version SET version_num = '0043' WHERE version_num = '0042';
