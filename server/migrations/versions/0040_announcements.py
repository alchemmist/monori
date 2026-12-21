# Copyright (c) 2026
"""Persist release announcements and per-user inboxes."""

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create empty inboxes without replaying older releases."""
    db = op.get_bind()
    definition = db.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE name='users' AND type='table'"
    ).scalar_one()
    if "AUTOINCREMENT" not in definition.upper():
        triggers = (
            db.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE tbl_name='users' AND type='trigger'"
            )
            .scalars()
            .all()
        )
        with op.batch_alter_table(
            "users", recreate="always", table_kwargs={"sqlite_autoincrement": True}
        ):
            pass
        for trigger in triggers:
            db.exec_driver_sql(trigger)
    op.execute("""
CREATE TABLE IF NOT EXISTS announcements (
  id TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  message TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  sender INTEGER REFERENCES users (id) ON DELETE SET NULL,
  recipients INTEGER NOT NULL DEFAULT 0
);
    """)
    op.execute("""
CREATE TABLE IF NOT EXISTS announcement_inbox (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  announcement_id TEXT NOT NULL REFERENCES announcements (id) ON DELETE CASCADE,
  is_read INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, announcement_id)
);
    """)


def downgrade() -> None:
    """Drop deliveries before their parent messages."""
    if op.get_bind().exec_driver_sql("SELECT 1 FROM announcements LIMIT 1").first():
        msg = "Archive and remove announcements before downgrading to 0039"
        raise RuntimeError(msg)
    op.execute("DROP TABLE announcement_inbox")
    op.execute("DROP TABLE announcements")
