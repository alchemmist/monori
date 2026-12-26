# Copyright (c) 2026
"""
Currency as a property of money, not of the app (issue #201).

Before 0046 every amount was reported in rubles. The account currency and
transaction metadata introduced in 0038 are not proof of denomination, so
reject ambiguous history before populating reporting amounts or rehashing.

``transactions.base_amount`` is the same money in the owner's reporting
currency, frozen at the rate for the transaction's date. It is the only column
aggregation may sum. Pure-ruble data backfills to ``amount``; a database with
foreign-currency history aborts with an actionable preflight instead, because
relabelling it would either report foreign money as rubles or invent history.

``exchange_rates`` holds rubles per unit per day — one pivot, so any pair of
currencies is two lookups — and ``users.base_currency`` says what to report in.

The dedup fingerprint gains the currency, so every existing row is rehashed in
place; leaving stale hashes behind would have the next sync treat the whole
ledger as new and duplicate it.
"""

import hashlib
from typing import NoReturn

from alembic import op
from sqlalchemy.engine import Connection

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

CREATE_RATES = """
CREATE TABLE IF NOT EXISTS exchange_rates (
  day TEXT NOT NULL,
  code TEXT NOT NULL,
  rub_per_unit REAL NOT NULL,
  source TEXT NOT NULL DEFAULT 'cbr',
  PRIMARY KEY (day, code)
)
"""

NOT_BLANK_INSERT = """
CREATE TRIGGER IF NOT EXISTS tx_currency_not_blank
BEFORE INSERT ON transactions WHEN TRIM(new.currency, CHAR(9, 10, 11, 12, 13, 32)) = ''
BEGIN
SELECT RAISE(ABORT, 'transaction currency must not be blank');
END
"""

NOT_BLANK_UPDATE = """
CREATE TRIGGER IF NOT EXISTS tx_currency_not_blank_upd
BEFORE UPDATE ON transactions WHEN TRIM(new.currency, CHAR(9, 10, 11, 12, 13, 32)) = ''
BEGIN
SELECT RAISE(ABORT, 'transaction currency must not be blank');
END
"""


BATCH = 1000


def _backfill(conn: Connection) -> None:
    rows = conn.exec_driver_sql(
        "SELECT id, account_id, date, amount, description, import_hash FROM transactions"
        " ORDER BY id LIMIT ?",
        (BATCH,),
    ).fetchall()
    while rows:
        for tid, account_id, date, amount, description, original in rows:
            identity = hashlib.sha256(
                f"{account_id}|{date}|{amount}|{description or ''}".encode()
            ).hexdigest()
            digest = hashlib.sha256(f"{identity}|RUB".encode()).hexdigest()
            import_digest = (
                hashlib.sha256(f"{original}|RUB".encode()).hexdigest()
                if original is not None
                else None
            )
            conn.exec_driver_sql(
                "UPDATE transactions SET currency='RUB', base_amount=amount, hash=?,"
                " import_hash=? WHERE id=?",
                (digest, import_digest, tid),
            )
        rows = conn.exec_driver_sql(
            "SELECT id, account_id, date, amount, description, import_hash FROM transactions"
            " WHERE id > ? ORDER BY id LIMIT ?",
            (rows[-1][0], BATCH),
        ).fetchall()


def _preflight_foreign_history(conn: Connection) -> None:
    """
    Refuse to relabel foreign-currency history as rubles.
    """
    count = conn.exec_driver_sql(
        "SELECT COUNT(*) FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id"
        " WHERE UPPER(TRIM(a.currency, CHAR(9, 10, 11, 12, 13, 32))) NOT IN ('', 'RUB')"
        " OR UPPER(TRIM(t.currency, CHAR(9, 10, 11, 12, 13, 32))) NOT IN ('', 'RUB')"
    ).scalar_one()
    if count:
        msg = (
            f"migration 0046 found {count} transaction(s) with a non-RUB account or transaction"
            " currency. Legacy amounts were reported in rubles. Verify statements and correct"
            " mistaken labels or export and reprice foreign history before retrying"
            " (docs/postgres-migration.md)."
        )
        raise RuntimeError(msg)


def upgrade() -> None:
    """
    Add dated transaction currencies and reporting amounts.
    """
    conn = op.get_bind()
    _preflight_foreign_history(conn)
    op.execute(
        "UPDATE accounts SET currency = COALESCE(NULLIF(UPPER("
        "TRIM(currency, CHAR(9, 10, 11, 12, 13, 32))), ''), 'RUB')"
    )
    op.execute("ALTER TABLE users ADD COLUMN base_currency TEXT NOT NULL DEFAULT 'RUB'")
    op.execute("ALTER TABLE transactions ADD COLUMN base_amount INTEGER NOT NULL DEFAULT 0")
    _backfill(conn)
    op.execute(CREATE_RATES)
    op.execute("CREATE INDEX IF NOT EXISTS idx_rates_code ON exchange_rates (code, day)")
    op.execute(NOT_BLANK_INSERT)
    op.execute(NOT_BLANK_UPDATE)


def downgrade() -> NoReturn:
    """
    Reject downgrade because application migrations are forward-only.
    """
    msg = "forward-only migrations"
    raise NotImplementedError(msg)
