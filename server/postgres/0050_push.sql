DO $$
BEGIN
    LOCK TABLE alembic_version IN EXCLUSIVE MODE;
    IF (SELECT count(*) FROM alembic_version) <> 1
        OR NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0049') THEN
        RAISE EXCEPTION 'Push migration requires revision 0049';
    END IF;
    CREATE TABLE push_devices (
        registration TEXT NOT NULL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users (id)
        ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
        installation TEXT NOT NULL,
        environment TEXT NOT NULL,
        topic TEXT NOT NULL,
        digest TEXT NOT NULL UNIQUE,
        encrypted TEXT NOT NULL,
        UNIQUE (user_id, installation)
    );
    CREATE TABLE push_outbox (
        registration TEXT NOT NULL REFERENCES push_devices (registration)
        ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
        event TEXT NOT NULL,
        batch TEXT NOT NULL,
        attempts BIGINT NOT NULL,
        available BIGINT NOT NULL,
        expires BIGINT NOT NULL,
        PRIMARY KEY (registration, event)
    );
    CREATE INDEX idx_push_available ON push_outbox (available);
    UPDATE alembic_version SET version_num = '0050' WHERE version_num = '0049';
END $$;
