UPDATE transactions SET category_id = NULL WHERE transfer_id IS NOT NULL AND category_id IS NOT NULL;
UPDATE alembic_version SET version_num = '0044' WHERE version_num = '0043';
