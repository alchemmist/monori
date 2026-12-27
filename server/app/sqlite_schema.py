# Copyright (c) 2026
"""Build the SQLite bootstrap script for both fresh databases and schema documentation."""

from pathlib import Path
from string import Template

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"

TABLES = (
    "category_group_types",
    "category_groups",
    "categories",
    "accounts",
    "bank_connections",
    "import_batches",
    "transactions",
    "splits",
    "users",
    "activity_events",
    "reconcile_events",
)
UUID7 = """
lower(printf('%08x-%04x-7%s-%s%s-%s',
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) >> 16,
    CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) & 65535,
    substr(hex(randomblob(2)),2), substr('89ab',1+(random() & 3),1),
    substr(hex(randomblob(2)),2), hex(randomblob(6))))
""".strip()


def _identity_columns() -> str:
    """Keep the generated UID triggers byte-identical to frozen migration 0035."""
    statements: list[str] = []
    for table in TABLES:
        update = Template("UPDATE $table SET uid=$value").substitute(table=table, value=UUID7)
        statements.extend(
            (
                f"ALTER TABLE {table} ADD COLUMN uid TEXT NOT NULL DEFAULT '';",
                f"{update};",
                f"CREATE UNIQUE INDEX idx_{table}_uid ON {table}(uid);",
                (
                    f"CREATE TRIGGER {table}_assign_uid AFTER INSERT ON {table}\n"
                    "WHEN NEW.uid = '' BEGIN\n"
                    f"  {update} WHERE id=NEW.id;\nEND;"
                ),
            )
        )
    return "\n".join(statements) + "\n"


def schema_sql() -> str:
    """Assemble the entire fresh schema before executing any statements."""
    parts = SCHEMA_PATH.parent / "schema"
    order = (parts / "order.txt").read_text().splitlines()
    return SCHEMA_PATH.read_text() + "".join(
        _identity_columns() if name == "identities" else (parts / name).read_text()
        for name in order
    )
