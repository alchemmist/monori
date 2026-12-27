DO $$
BEGIN
    LOCK TABLE alembic_version IN EXCLUSIVE MODE;
    IF (SELECT count(*) FROM alembic_version) <> 1
        OR NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0046') THEN
        RAISE EXCEPTION 'Exchange rate migration requires revision 0046';
    END IF;
    ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
    CREATE TABLE exchange_rates (
        day TEXT NOT NULL CHECK (
            day COLLATE "C" ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND to_char(day::date, 'YYYY-MM-DD') = day
        ),
        code TEXT NOT NULL CHECK (code COLLATE "C" ~ '^[A-Z]{3}$'),
        numerator BIGINT NOT NULL CHECK (numerator > 0),
        denominator BIGINT NOT NULL CHECK (denominator > 0),
        source TEXT NOT NULL DEFAULT 'cbr',
        PRIMARY KEY (day, code)
    );
    CREATE INDEX idx_rates_code ON exchange_rates (code, day);
    UPDATE alembic_version SET version_num = '0047' WHERE version_num = '0046';
END $$;
