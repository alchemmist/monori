# Copyright (c) 2026
"""
Persist optional first-run progress independently of the ledger.
"""

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """
    Existing users have no progress until their first save.
    """
    op.execute("""
CREATE TABLE IF NOT EXISTS onboarding_progress (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL CHECK (
    typeof(revision) = 'integer' AND revision BETWEEN 1 AND 9007199254740991
  ),
  step INTEGER NOT NULL CHECK (typeof(step) = 'integer' AND step BETWEEN 0 AND 6),
  completed INTEGER NOT NULL CHECK (completed = (step = 6)),
  skipped INTEGER NOT NULL CHECK (skipped IN (0, 1) AND completed + skipped <= 1)
);
""")


def downgrade() -> None:
    """
    Do not silently remove saved progress.
    """
    if op.get_bind().exec_driver_sql("SELECT 1 FROM onboarding_progress LIMIT 1").first():
        msg = "Archive and remove onboarding progress before downgrading to 0051"
        raise RuntimeError(msg)
    op.execute("DROP TABLE onboarding_progress")
