DO $$
BEGIN
    LOCK TABLE alembic_version IN EXCLUSIVE MODE;
    IF (SELECT count(*) FROM alembic_version) <> 1
        OR NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0050') THEN
        RAISE EXCEPTION 'Financial create receipts migration requires revision 0050';
    END IF;
    CREATE TABLE financial_create_receipts (
        user_id BIGINT NOT NULL REFERENCES users (id)
        ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
        idempotency_key TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        result_id TEXT NOT NULL,
        PRIMARY KEY (user_id, idempotency_key)
    );
    UPDATE alembic_version SET version_num = '0051' WHERE version_num = '0050';
END $$;
