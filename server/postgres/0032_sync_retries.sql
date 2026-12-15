ALTER TABLE sync_schedules ADD COLUMN retry_count BIGINT NOT NULL DEFAULT 0
CHECK (retry_count BETWEEN 0 AND 3);
UPDATE alembic_version SET version_num = '0032'
WHERE version_num = '0031';
