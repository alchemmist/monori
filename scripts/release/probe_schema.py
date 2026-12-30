# Copyright (c) 2026
"""Exercise the actual PreSync upgrader against only a disposable rehearsal cluster."""

import runpy
import sys
from pathlib import Path

import psycopg


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def revision(db):
    [row] = db.execute("SELECT version_num FROM public.alembic_version").fetchall()
    return row[0]


def main(root, script):
    require(
        root.parent == Path("/tmp") and root.name.startswith("monori-compat."), "Not a rehearsal"
    )
    dsn = f"postgresql:///monori_compat?host={root}&port=55442"
    migrations = root / "new/monori/server/postgres"
    target = (migrations / "revision").read_text().strip()
    upgrade = runpy.run_path(script)["upgrade"]
    with psycopg.connect(dsn, autocommit=True) as db:
        directory = db.execute("SHOW data_directory").fetchone()[0]
        require(Path(directory).samefile(root / "pg"), "Unexpected PostgreSQL data directory")
        previous = revision(db)
        with psycopg.connect(dsn) as blocker:
            blocker.execute("LOCK TABLE public.alembic_version IN ACCESS EXCLUSIVE MODE")
            try:
                with db.transaction():
                    db.execute("SET LOCAL statement_timeout = '15s'")
                    upgrade(db, migrations)
            except psycopg.errors.LockNotAvailable:
                print("Verified bounded lock timeout")
            else:
                raise SystemExit("Migrator ignored conflicting lock")
        require(revision(db) == previous, "Lock failure changed the revision")
        for _ in range(2):
            with db.transaction():
                upgrade(db, migrations)
            require(revision(db) == target, "Wrong revision after upgrade")
        print("Verified synthetic upgrade and repeat", previous, target)
        broken = root / "broken"
        broken.mkdir()
        future = f"{int(target) + 1:04d}"
        (broken / "revision").write_text(future)
        (broken / f"{future}_rollback.sql").write_text(
            "CREATE TABLE public.monori_rollback_probe (id integer); SELECT 1 / 0;"
        )
        try:
            with db.transaction():
                upgrade(db, broken)
        except psycopg.errors.DivisionByZero:
            require(revision(db) == target, "Failed migration advanced the revision")
            require(
                db.execute("SELECT to_regclass('public.monori_rollback_probe')").fetchone()
                == (None,),
                "Failed migration retained DDL",
            )
        else:
            raise SystemExit("Broken migration unexpectedly succeeded")
        (broken / "revision").write_text(f"{int(target) - 1:04d}")
        try:
            with db.transaction():
                upgrade(db, broken)
        except ValueError as exc:
            require("refusing downgrade" in str(exc), "Unexpected migration rejection")
        else:
            raise SystemExit("Older migrator accepted newer schema")
        require(revision(db) == target, "Downgrade modified schema")
        print("Verified failed DDL rollback and downgrade refusal")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
