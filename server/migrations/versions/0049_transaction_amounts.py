# Copyright (c) 2026
"""
Reserve independent reporting and actual debit amounts without valuing history.
"""

import sqlite3

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def _begin_write() -> None:
    """
    Include both DDL statements and the stamp in one transaction on legacy sqlite3.
    """
    db = op.get_bind().connection.driver_connection
    if isinstance(db, sqlite3.Connection) and not db.in_transaction:
        op.execute("BEGIN IMMEDIATE")


def _has_canonical_amount_columns(columns: tuple[str, str]) -> bool:
    """
    Accept only the exact trailing definitions produced by the 0049 bootstrap.

    SQLite omits CHECK expressions from table_xinfo, so matching metadata alone
    cannot establish compatibility. Reject even reformatted definitions.
    """
    db = op.get_bind()
    existing = db.exec_driver_sql(
        'SELECT name, type, "notnull", dflt_value, pk, hidden'
        " FROM pragma_table_xinfo('transactions')"
        " WHERE name IN ('base_amount', 'actual_account_debit') ORDER BY cid"
    ).all()
    if not existing:
        return False
    schema = db.exec_driver_sql(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name='transactions'"
    ).scalar_one()
    if existing != [
        ("base_amount", "INTEGER", 0, None, 0, 0),
        ("actual_account_debit", "INTEGER", 0, None, 0, 0),
    ] or not schema.endswith(", " + ", ".join(columns) + ")"):
        msg = "Found incompatible transaction amount columns before 0049"
        raise RuntimeError(msg)
    return True


def upgrade() -> None:
    """
    Replay safely on a validated current schema adopted before its first stamp.
    """
    _begin_write()
    columns = (
        """
base_amount INTEGER CHECK (
  base_amount IS NULL OR typeof(base_amount) = 'integer'
)
        """.strip(),
        """
actual_account_debit INTEGER CHECK (
  actual_account_debit IS NULL OR (
    typeof(actual_account_debit) = 'integer' AND actual_account_debit >= 0
  )
)
        """.strip(),
    )
    if _has_canonical_amount_columns(columns):
        return
    for column in columns:
        op.execute(f"ALTER TABLE transactions ADD COLUMN {column}")


def downgrade() -> None:
    """
    Never discard a stored value, even a zero reporting amount.
    """
    _begin_write()
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM transactions"
            " WHERE base_amount IS NOT NULL OR actual_account_debit IS NOT NULL LIMIT 1"
        )
        .first()
    ):
        msg = "Archive and clear transaction amounts before downgrading to 0048"
        raise RuntimeError(msg)
    op.execute("ALTER TABLE transactions DROP COLUMN actual_account_debit")
    op.execute("ALTER TABLE transactions DROP COLUMN base_amount")
