DO $$
BEGIN
    LOCK TABLE alembic_version IN EXCLUSIVE MODE;
    IF (SELECT count(*) FROM alembic_version) <> 1
        OR NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0048') THEN
        RAISE EXCEPTION 'Transaction amount migration requires revision 0048';
    END IF;
    -- A single upgrade transaction can still have deferred FK checks from 0045.
    SET CONSTRAINTS ALL IMMEDIATE;
    ALTER TABLE transactions
        ADD COLUMN base_amount BIGINT,
        ADD COLUMN actual_account_debit BIGINT CHECK (actual_account_debit >= 0);
    UPDATE alembic_version SET version_num = '0049' WHERE version_num = '0048';
END $$;
