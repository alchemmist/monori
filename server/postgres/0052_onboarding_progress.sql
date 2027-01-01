DO $$
BEGIN
    LOCK TABLE alembic_version IN EXCLUSIVE MODE;
    IF (SELECT count(*) FROM alembic_version) <> 1
        OR NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0051') THEN
        RAISE EXCEPTION 'Onboarding migration requires revision 0051';
    END IF;
    CREATE TABLE onboarding_progress (
        user_id BIGINT PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
        revision BIGINT NOT NULL CHECK (revision BETWEEN 1 AND 9007199254740991),
        step BIGINT NOT NULL CHECK (step BETWEEN 0 AND 6),
        completed BIGINT NOT NULL CHECK (completed = (step = 6)::INTEGER),
        skipped BIGINT NOT NULL CHECK (skipped IN (0, 1) AND completed + skipped <= 1)
    );
    UPDATE alembic_version SET version_num = '0052' WHERE version_num = '0051';
END $$;
