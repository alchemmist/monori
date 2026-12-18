# Copyright (c) 2026
"""
Backfill stable UUIDv7 keys and add private ledger selections.
"""

from string import Template

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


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


def upgrade() -> None:
    """
    Populate UUIDs and preserve existing foreign keys.
    """
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN uid TEXT NOT NULL DEFAULT ''")
        update = Template("UPDATE $table SET uid=$value").substitute(table=table, value=UUID7)
        op.execute(update)
        op.execute(f"CREATE UNIQUE INDEX idx_{table}_uid ON {table}(uid)")
        op.execute(
            f"CREATE TRIGGER {table}_assign_uid AFTER INSERT ON {table}\n"
            "WHEN NEW.uid = '' BEGIN\n"
            f"  {update} WHERE id=NEW.id;\nEND"
        )
    op.execute("""
CREATE TABLE transaction_selections (
  id TEXT PRIMARY KEY NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  digest TEXT NOT NULL,
  size INTEGER NOT NULL,
  UNIQUE(user_id, digest)
)
""")
    op.execute("""
CREATE TABLE transaction_selection_items (
  selection_id TEXT NOT NULL REFERENCES transaction_selections(id) ON DELETE CASCADE,
  transaction_uid TEXT NOT NULL REFERENCES transactions(uid) ON DELETE CASCADE,
  PRIMARY KEY(selection_id, transaction_uid)
)
""")
    op.execute(
        "CREATE INDEX idx_selection_transaction ON transaction_selection_items(transaction_uid)"
    )


def downgrade() -> None:
    """
    Remove links before dropping the referenced UUIDs.
    """
    op.execute("DROP TABLE transaction_selection_items")
    op.execute("DROP TABLE transaction_selections")
    for table in TABLES:
        op.execute(f"DROP TRIGGER {table}_assign_uid")
        op.execute(f"DROP INDEX idx_{table}_uid")
        op.execute(f"ALTER TABLE {table} DROP COLUMN uid")
