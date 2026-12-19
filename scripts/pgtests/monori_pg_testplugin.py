"""Isolate integration tests in the disposable Unix-socket cluster created by run.sh."""

import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from import_postgres_0021 import transfer


@pytest.fixture
def pg_source(tmp_path):
    from monori.server.app import db as dbmod

    path = tmp_path / "src.sqlite"
    dbmod.connect(path).close()
    return path


@pytest.fixture(autouse=True)
def pg_target(monkeypatch, pg_source):
    root = Path(os.environ["MONORI_TEST_CLUSTER"])
    if not root.is_absolute() or not root.name.startswith("monori-pgtests."):
        raise ValueError("Expected a private test cluster")
    url = f"postgresql:///monori_test?host={root}&port=55442"
    with psycopg.connect(url) as db:
        actual = db.execute("SELECT current_setting('data_directory')").fetchone()[0]
        if Path(actual).resolve() != (root / "db").resolve():
            raise ValueError("Wrong test server")
        db.execute("DROP SCHEMA IF EXISTS console_scratch CASCADE")
        db.execute("CREATE SCHEMA console_scratch AUTHORIZATION monori_console")
        db.execute("DROP SCHEMA public CASCADE")
        db.execute("CREATE SCHEMA public")
        with closing(sqlite3.connect(pg_source)) as src:
            transfer(src, db)
        db.execute("GRANT USAGE ON SCHEMA public TO monori_console")
        db.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO monori_console"
        )
        db.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO monori_console")
    monkeypatch.setenv(
        "MONORI_CONSOLE_DATABASE_URL",
        url.replace("postgresql:///", "postgresql://monori_console@/"),
    )
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    return url
