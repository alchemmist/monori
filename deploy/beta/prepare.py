# Copyright (c) 2026
"""Prepare only the database bound to this disposable Kosm preview."""

import os
from pathlib import Path

import psycopg


def rehearse() -> None:
    """Migrate a historical checkout for the release rehearsal; do not seed a reviewer."""
    target = psycopg.conninfo.conninfo_to_dict(os.environ["KOSM_POSTGRES_DSN"])
    root = Path(target["host"])
    if not (
        root.name.startswith("monori-compat.")
        and root.parent == Path("/") / "tmp"
        and target
        == {
            "host": str(root),
            "port": "55442",
            "options": "-crole=monori_owner",
            "dbname": "monori_compat",
        }
    ):
        msg = "Not a private release rehearsal"
        raise RuntimeError(msg)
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
            msg = "Preview schema revision mismatch"
            raise RuntimeError(msg)
        # Unlike SQLite imports, fresh previews have no group types. Repair older previews too.
        db.execute(
            "INSERT INTO category_group_types (type, transaction_sign, is_goal) VALUES "
            "('income', 1, 0), ('expense', -1, 0), ('goal', -1, 1) "
            "ON CONFLICT (type) DO NOTHING"
        )


if __name__ == "__main__":
    if os.environ.get("MONORI_SCHEMA_REHEARSAL") == "1":
        rehearse()
    else:
        from monori.server.fixtures.preview import prepare

        prepare()
