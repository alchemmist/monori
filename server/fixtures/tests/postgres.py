# Copyright (c) 2026
"""Run explicitly under scripts/pgtests/run.sh in a private migrated cluster."""

import json
import os
import secrets
import sqlite3
import struct
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import monori_mfk
import psycopg
import pytest
from fastapi.testclient import TestClient

from monori.server.app.main import app
from monori.server.fixtures.postgres import RefusedError, main, seed
from monori.server.fixtures.story import generate


def sign_in(name: str, password: str) -> TestClient:
    client = TestClient(app)
    token = client.post(
        "/api/auth/token", data={"username": f"{name}@example.invalid", "password": password}
    )
    assert token.status_code == 200
    client.headers["Authorization"] = "Bearer " + token.json()["access_token"]
    return client


def _check_budget(client: TestClient, ids: dict[str, int]) -> None:
    view = client.get("/api/budgets/view?floor=2026&year=2026")
    assert view.status_code == 200
    meta, size, _ = struct.unpack_from("<III", view.content, 4)
    table = view.content[16 + meta : 16 + meta + size]
    packet = view.content[16 + meta + size :]
    assert table == monori_mfk.budget_table(packet, 2026)
    words = [value for (value,) in struct.iter_unpack("<q", table)]
    version, categories, groups = words[:3]
    assert version == 1
    width = 4 * categories + 3 * groups + 6
    first = json.loads(view.content[16 : 16 + meta])["start"]
    assert first == 2023
    header = 3 + categories + groups
    assert len(words) == header + 24 * width
    june = header + (12 + 5) * width
    totals = words[june + width - 6 : june + width]
    assert totals[0] == 14500000
    assert totals[3] == 6500000 + 2000000 + 50000 + 29900 + 600000 + 3500000
    assert totals[5] == 50000 - 8 * 23500
    for key, balance in [("goal.home", 126000000), ("goal.bike", 320000)]:
        start = june + 4 * words[3 : 3 + categories].index(ids[key])
        assert words[start + 2] == balance
    may_food = june - width + 4 * words[3 : 3 + categories].index(ids["food"])
    market = 477034 + 433321 + 475547 + 470046
    assert words[may_food + 1] == -(market + 40000 + 10000 + 20000)
    for category, plan, outflow in [
        ("coffee", 50000, -188000),
        ("rent", 6500000, -6500000),
        ("food", 2000000, -1363805),
    ]:
        start = june + 4 * words[3 : 3 + categories].index(ids[category])
        assert words[start : start + 2] == [plan, outflow]
        if category == "coffee":
            assert words[start - 12 * width + 1] == -15 * 23500


def test_login_and_budget(pg_target: str, password: str) -> None:
    story = generate()
    copy = seed(story, password)
    assert copy.created
    client = sign_in("demo", password)
    data = client.get("/api/snapshot").json()
    assert len(data["transactions"]) == 960
    assert len(data["transfers"]) == 72
    assert len(data["budgets"]) == 259
    assert not data["connections"]
    rows = {r["id"]: r for r in data["transactions"]}
    assert copy.ids["hidden.verification"] not in rows
    assert rows[copy.ids["refund.atlas"]]["refundOfId"] == copy.ids["purchase.atlas"]
    assert len(rows[copy.ids["purchase.coat"]]["refundIds"]) == 2
    picnic = rows[copy.ids["purchase.picnic"]]
    assert sum(p["amount"] for p in picnic["splits"]) == picnic["amount"] == -100001
    _check_budget(client, copy.ids)
    with psycopg.connect(pg_target) as db:
        assert db.execute(
            "SELECT is_admin,ledger_revision>0,base_currency FROM users WHERE id=%s",
            (copy.user_id,),
        ).fetchone() == (0, True, "RUB")
    cell = {"year": 2026, "month": 6, "amount": 77700, "categoryId": copy.ids["coffee"]}
    assert client.put("/api/budgets", json=cell).status_code == 200
    with psycopg.connect(pg_target) as db:
        revision = db.execute(
            "SELECT ledger_revision FROM users WHERE id=%s", (copy.user_id,)
        ).fetchone()
    assert not seed(story, password).created
    with psycopg.connect(pg_target) as db:
        assert (
            db.execute("SELECT ledger_revision FROM users WHERE id=%s", (copy.user_id,)).fetchone()
            == revision
        )
    assert cell in client.get("/api/snapshot").json()["budgets"]


@pytest.fixture
def repeatable_read(pg_target: str) -> Iterator[None]:
    with psycopg.connect(pg_target, autocommit=True) as db:
        default = db.execute("SHOW default_transaction_isolation").fetchone()
        db.execute(
            "ALTER DATABASE monori_test SET default_transaction_isolation = 'repeatable read'"
        )
        try:
            yield
        finally:
            db.execute("ALTER DATABASE monori_test RESET default_transaction_isolation")
            with psycopg.connect(pg_target) as fresh:
                assert fresh.execute("SHOW default_transaction_isolation").fetchone() == default


@pytest.mark.usefixtures("repeatable_read")
def test_concurrent_startup_and_isolation(pg_target: str, password: str) -> None:
    story = generate()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(seed, story, password) for _ in range(2)]
        a, b = (f.result(timeout=30) for f in futures)
    assert a.created != b.created
    assert a.user_id == b.user_id
    assert a.ids == b.ids
    reviewer = seed(story, password, name="reviewer")
    assert reviewer.user_id != a.user_id
    assert reviewer.ids.keys() == a.ids.keys()
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT count(*) FROM transactions").fetchone() == (1922,)
        assert db.execute("SELECT count(*) FROM transfers").fetchone() == (144,)
        assert db.execute(
            "SELECT count(*) FROM transactions t JOIN accounts a ON t.account_id=a.id "
            "JOIN categories c ON t.category_id=c.id JOIN category_groups g ON c.group_id=g.id "
            "WHERE a.user_id<>g.user_id"
        ).fetchone() == (0,)
        db.execute(
            "UPDATE transactions SET comment=%s WHERE id=%s",
            ("manual edit", a.ids["purchase.pending"]),
        )
    assert not seed(story, password).created
    with psycopg.connect(pg_target) as db:
        assert db.execute(
            "SELECT comment FROM transactions WHERE id=%s", (a.ids["purchase.pending"],)
        ).fetchone() == ("manual edit",)
        assert db.execute(
            "SELECT comment FROM transactions WHERE id=%s", (reviewer.ids["purchase.pending"],)
        ).fetchone() == ("For Mum 🌷",)


def test_legacy_marker_and_version_change(pg_target: str, password: str) -> None:
    with psycopg.connect(pg_target) as db:
        db.execute("CREATE TABLE preview_seed_v1 (id integer PRIMARY KEY)")
        db.execute(
            "INSERT INTO users (email,email_canonical,password_hash,created_at) VALUES "
            "('preview@example.invalid','preview@example.invalid','disabled',CURRENT_TIMESTAMP::text)"
        )
        db.execute(
            "INSERT INTO accounts(user_id,name,type) "
            "SELECT id,'Synthetic cash','cash' FROM users WHERE email='preview@example.invalid'"
        )
    copy = seed(generate(), password)
    with pytest.raises(RefusedError, match="version"):
        seed(generate(seed=42), password)
    with pytest.raises(RefusedError, match="identity"):
        seed(generate(), secrets.token_urlsafe(24))
    with psycopg.connect(pg_target) as db:
        assert db.execute(
            "SELECT u.password_hash,a.name FROM users u JOIN accounts a ON u.id=a.user_id "
            "WHERE u.id<>%s",
            (copy.user_id,),
        ).fetchall() == [("disabled", "Synthetic cash")]
        assert db.execute("SELECT count(*) FROM fixture_copies").fetchone() == (1,)
        db.execute("UPDATE fixture_copies SET version=2 WHERE user_id=%s", (copy.user_id,))
    with pytest.raises(RefusedError, match="version"):
        seed(generate(), password)


def test_unreviewed_schema(pg_target: str, password: str) -> None:
    with psycopg.connect(pg_target, autocommit=True) as db:
        previous = db.execute("SELECT version_num FROM alembic_version").fetchone()
        assert previous is not None
        try:
            db.execute("UPDATE alembic_version SET version_num='9999'")
            with pytest.raises(RefusedError, match="Unsupported PostgreSQL revision"):
                seed(generate(), password)
            assert db.execute("SELECT to_regclass('public.fixture_copies')").fetchone() == (None,)
            assert db.execute("SELECT count(*) FROM users").fetchone() == (0,)
        finally:
            db.execute("UPDATE alembic_version SET version_num=%s", previous)


def test_atomic_failure(pg_target: str, password: str) -> None:
    with psycopg.connect(pg_target) as db:
        db.execute("ALTER TABLE splits ADD CONSTRAINT reject_picnic CHECK (amount <> -60001)")
    with pytest.raises(sqlite3.IntegrityError, match="integrity constraint"):
        seed(generate(), password)
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT to_regclass('public.fixture_copies')").fetchone() == (None,)
        assert db.execute("SELECT count(*) FROM transactions").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM users").fetchone() == (0,)


def test_refusal_precedes_writes(
    pg_target: str, password: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    story = generate()
    with monkeypatch.context() as env:
        env.delenv("MONORI_TEST_CLUSTER")
        with pytest.raises(RefusedError, match="private pgtests"):
            seed(story, password)
    with monkeypatch.context() as env:
        env.setenv("MONORI_FIXTURE_TARGET", "production")
        with pytest.raises(RefusedError, match="Explicit"):
            seed(story, password)
    with monkeypatch.context() as env:
        env.setenv("MONORI_ADMIN_EMAILS", "Demo+Admin@Example.INVALID")
        with pytest.raises(RefusedError, match="non-admin"):
            seed(story, password)
    marker = Path(os.environ["MONORI_TEST_CLUSTER"]) / "fixture-cluster"
    old = marker.read_text()
    try:
        marker.write_text("different cluster")
        with pytest.raises(RefusedError, match="owned"):
            seed(story, password)
    finally:
        marker.write_text(old)
    with psycopg.connect(pg_target) as db:
        db.execute(
            "INSERT INTO users(email,email_canonical,password_hash,created_at) VALUES "
            "('demo@example.invalid','demo@example.invalid','disabled',CURRENT_TIMESTAMP::text)"
        )
    with pytest.raises(RefusedError, match="unmarked"):
        seed(story, password)
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT to_regclass('public.fixture_copies')").fetchone() == (None,)
        assert db.execute("SELECT count(*) FROM accounts").fetchone() == (0,)


@pytest.mark.usefixtures("pg_target")
def test_cli(
    password: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MONORI_FIXTURE_PASSWORD", password)
    monkeypatch.setattr("sys.argv", ["postgres", "--name", "worker-1", "--seed", "21"])
    expected = generate(seed=21)
    for created in (True, False):
        main()
        report = json.loads(capsys.readouterr().out)
        assert report == {
            "version": 3,
            "as_of": expected.as_of.isoformat(),
            "seed": 21,
            "fingerprint": expected.fingerprint(),
            "created": created,
        }
