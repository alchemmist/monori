ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
CREATE TABLE exchange_rates (
  day TEXT NOT NULL,
  code TEXT NOT NULL,
  rub_per_unit DOUBLE PRECISION NOT NULL,
  source TEXT NOT NULL DEFAULT 'cbr',
  PRIMARY KEY (day, code)
);
CREATE INDEX idx_rates_code ON exchange_rates (code, day);
UPDATE alembic_version SET version_num = '0047'
WHERE version_num = '0046';
