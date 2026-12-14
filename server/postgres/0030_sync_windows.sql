ALTER TABLE sync_runs ADD COLUMN window_progress TEXT;
UPDATE alembic_version SET version_num = '0030'
WHERE version_num = '0029';
