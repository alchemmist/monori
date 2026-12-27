# Copyright (c) 2026
"""Use a separate non-superuser database matching Kosm's ownership model."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.postgres import Copy, RefusedError
from monori.server.fixtures.preview import _initialize, _migrate
from monori.server.fixtures.tests.postgres import sign_in

_PRINCIPAL = "kosm_test"


def _run(url: str, password: str) -> Copy:
    with closing(Connection(url)) as db, db:
        return _initialize(db, _PRINCIPAL, password)


@pytest.fixture
def preview(pg_target: str, monkeypatch: pytest.MonkeyPatch) -> str:
    url = make_conninfo(
        host=os.environ["MONORI_TEST_CLUSTER"], port=55442, user=_PRINCIPAL, dbname=_PRINCIPAL
    )
    with psycopg.connect(pg_target, autocommit=True) as db:
        db.execute("DROP DATABASE IF EXISTS kosm_test")
        db.execute("DROP ROLE IF EXISTS kosm_test")
        db.execute("CREATE ROLE kosm_test LOGIN NOINHERIT")
        db.execute("CREATE DATABASE kosm_test OWNER kosm_test")
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    monkeypatch.setenv("MONORI_REVIEWER_EMAIL", "reviewer@example.invalid")
    return url


def test_migration_restart_and_ownership(preview: str, password: str) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(_run, preview, password) for _ in range(2)]
        first, second = [job.result(timeout=30) for job in jobs]
    assert first.created != second.created
    assert first.ids == second.ids
    client = sign_in("reviewer", password)
    ledger = client.get("/api/snapshot").json()
    assert len(ledger["transactions"]) == 960
    assert len(ledger["budgets"]) == 259
    assert len(ledger["transfers"]) == 72
    assert not ledger["connections"]
    denied = client.post(
        "/api/connections", json={"bank": "fns", "kind": "direct", "credentials": {}}
    )
    assert denied.status_code == 403
    item = first.ids["purchase.pending"]
    client.patch(f"/api/transactions/{item}", json={"comment": "reviewer note"}).raise_for_status()
    assert not _run(preview, password).created
    with pytest.raises(RefusedError, match="identity"):
        _run(preview, secrets.token_urlsafe(32))
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT is_admin FROM users").fetchall() == [(0,)]
        assert db.execute("SELECT comment FROM transactions WHERE id=%s", (item,)).fetchone() == (
            "reviewer note",
        )
        assert db.execute("SELECT count(*) FROM transactions").fetchone() == (961,)
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "INSERT INTO bank_connections(user_id,bank,kind,created_at,updated_at) "
                "VALUES (%s,'fns','direct','2026-01-01','2026-01-01')",
                (first.user_id,),
            )
        db.rollback()


def test_previous_disabled_user_not_reused(preview: str, password: str) -> None:
    with closing(Connection(preview)) as db, db:
        _migrate(db)
        db.execute("CREATE TABLE preview_seed_v1(id integer PRIMARY KEY)")
        db.execute(
            "INSERT INTO users(email,email_canonical,password_hash,created_at) VALUES "
            "('preview@example.invalid','preview@example.invalid','disabled','2025-01-01')"
        )
        db.execute(
            "INSERT INTO accounts(user_id,name,type) SELECT id,'Synthetic cash','cash' FROM users"
        )
    copy = _run(preview, password)
    with psycopg.connect(preview) as db:
        legacy = db.execute(
            "SELECT u.password_hash,a.name FROM users u JOIN accounts a ON u.id=a.user_id "
            "WHERE u.id<>%s",
            (copy.user_id,),
        ).fetchall()
        assert legacy == [("disabled", "Synthetic cash")]
        assert db.execute("SELECT count(*) FROM fixture_copies").fetchone() == (1,)


def test_refusal_precedes_schema(preview: str, password: str, pg_target: str) -> None:
    with pytest.raises(RefusedError, match="unprivileged"):
        _run(pg_target, password)
    with psycopg.connect(preview) as db:
        db.execute("CREATE TABLE unrelated(id integer)")
    with pytest.raises(RefusedError, match="nonempty"):
        _run(preview, password)
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT to_regclass('public.users')").fetchone() == (None,)
