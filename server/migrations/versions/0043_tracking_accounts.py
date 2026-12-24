# Copyright (c) 2026
"""
Allow accounts outside the envelope budget.
"""

import sqlite3

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def _replace_types(types: str) -> None:
    connection = op.get_bind()
    driver = connection.connection.driver_connection
    if isinstance(driver, sqlite3.Connection) and not driver.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    triggers = connection.exec_driver_sql(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger'"
    ).fetchall()
    for name, _ in triggers:
        quoted = connection.dialect.identifier_preparer.quote_identifier(name)
        connection.exec_driver_sql(f"DROP TRIGGER {quoted}")
    with op.batch_alter_table(
        "accounts", naming_convention={"ck": "ck_%(table_name)s_type"}
    ) as batch:
        batch.drop_constraint("ck_accounts_type", type_="check")
        batch.create_check_constraint("ck_accounts_type", f"type IN ({types})")
    for _, sql in triggers:
        connection.exec_driver_sql(sql)


def upgrade() -> None:
    """
    Preserve existing account types and allow tracking accounts.
    """
    _replace_types("'card','cash','savings','other','tracking'")


def downgrade() -> None:
    """
    Do not silently move tracking balances into the budget.
    """
    if (
        op.get_bind()
        .exec_driver_sql("SELECT 1 FROM accounts WHERE type='tracking' LIMIT 1")
        .first()
    ):
        msg = "Remove tracking accounts before downgrading to 0042"
        raise RuntimeError(msg)
    _replace_types("'card','cash','savings','other'")
