"""Prepare only the database bound to this disposable Kosm preview."""

import os
from pathlib import Path

import psycopg


def prepare() -> None:
    """Apply pending numbered migrations and seed the synthetic ledger atomically."""
    root = Path("server/postgres")
    with psycopg.connect(os.environ["KOSM_POSTGRES_DSN"]) as db:
        db.execute("SELECT pg_advisory_xact_lock(701)")
        if db.execute("SELECT to_regclass('public.alembic_version')").fetchone()[0] is None:
            db.execute((root / "0021_oidc_identities.sql").read_text())
            db.execute("INSERT INTO alembic_version VALUES ('0021')")
        for migration in sorted(root.glob("[0-9][0-9][0-9][0-9]_*.sql")):
            version = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            if migration.name[:4] > version:
                db.execute(migration.read_text())
        if (
            db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            != (root / "revision").read_text().strip()
        ):
            raise RuntimeError("Preview schema revision mismatch")
        # Unlike SQLite imports, fresh previews have no group types. Repair older previews too.
        db.execute(
            "INSERT INTO category_group_types (type, transaction_sign, is_goal) VALUES "
            "('income', 1, 0), ('expense', -1, 0), ('goal', -1, 1) "
            "ON CONFLICT (type) DO NOTHING"
        )
        if db.execute("SELECT to_regclass('public.preview_seed_v1')").fetchone()[0] is None:
            db.execute("CREATE TABLE preview_seed_v1 (id integer PRIMARY KEY)")
            user = db.execute(
                "INSERT INTO users (email, email_canonical, password_hash, created_at) VALUES ('preview@example.invalid', 'preview@example.invalid', 'disabled', CURRENT_TIMESTAMP::text) RETURNING id"
            ).fetchone()[0]
            db.execute(
                "INSERT INTO accounts (user_id,name,type) VALUES (%s,'Synthetic cash','cash')",
                (user,),
            )


if __name__ == "__main__":
    prepare()
