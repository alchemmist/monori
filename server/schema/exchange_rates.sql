ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB';
CREATE TABLE IF NOT EXISTS exchange_rates (
  day TEXT NOT NULL CHECK (
    day BETWEEN '0001-01-01' AND '9999-12-31' AND day IS date(day, '+0 days')
  ),
  code TEXT NOT NULL CHECK (
    typeof(code) = 'text' AND code GLOB '[A-Z][A-Z][A-Z]' AND instr(code, char(0)) = 0
  ),
  numerator INTEGER NOT NULL CHECK (typeof(numerator) = 'integer' AND numerator > 0),
  denominator INTEGER NOT NULL CHECK (typeof(denominator) = 'integer' AND denominator > 0),
  source TEXT NOT NULL DEFAULT 'cbr',
  PRIMARY KEY (day, code)
);
CREATE INDEX IF NOT EXISTS idx_rates_code ON exchange_rates (code, day);
