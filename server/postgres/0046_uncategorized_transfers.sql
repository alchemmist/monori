-- Irreversible: restore the pre-upgrade backup before resuming writes to roll back.
-- Saved pre-link categories in transfers.out_category_id and in_category_id are separate.
UPDATE transactions SET category_id = NULL
WHERE transfer_id IS NOT NULL AND category_id IS NOT NULL;
UPDATE alembic_version SET version_num = '0046'
WHERE version_num = '0045';
