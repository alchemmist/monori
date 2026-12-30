# Copyright (c) 2026
"""Exercise the browser contract on a private database."""

from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from monori.server.app import db, demo
from monori.server.app.auth import current_user


def _open(client: TestClient) -> dict[str, str]:
    result = client.post(
        "/api/auth/demo", headers={"X-Monori-Demo": "1", "Host": "prestable.monori.alchemmist.xyz"}
    )
    assert result.status_code == 200
    return {"Authorization": "Bearer " + result.json()["token"]}


def test_read_only(anon: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("MONORI_DEMO_MODE", "MONORI_FIXTURE_TARGET", "MONORI_OIDC_REDIRECT_URI"):
        monkeypatch.delenv(key, raising=False)
    auth = _open(anon)
    assert anon.get("/api/auth/me", headers=auth).json()["isAdmin"] is False
    assert len(anon.get("/api/snapshot", headers=auth).json()["transactions"]) == 960
    assert anon.put("/api/budgets", headers=auth, json={}).status_code == 403
    assert anon.get("/api/snapshot").status_code == 401
    assert (
        anon.get("/api/snapshot", headers={"Authorization": "Bearer demo.invalid"}).status_code
        == 401
    )
    with closing(db.connect()) as c:
        assert c.execute("SELECT count(*) FROM users").fetchall()[0][0] == 0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MONORI_DEMO_MODE", "rw"),
        ("MONORI_FIXTURE_TARGET", "kosm-pr"),
        ("MONORI_OIDC_REDIRECT_URI", "https://prestable.monori.alchemmist.xyz/oidc/callback"),
    ],
)
def test_isolated_writes(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    monkeypatch.setenv(key, value)
    first = _open(anon)
    second = _open(anon)

    assert (
        anon.get("/api/auth/me", headers=first).json()["id"]
        != anon.get("/api/auth/me", headers=second).json()["id"]
    )

    def cell(headers: dict[str, str]) -> dict[str, int]:
        result: dict[str, int] = anon.get("/api/snapshot", headers=headers).json()["budgets"][0]
        return result

    before = cell(first)
    edit = {**before, "amount": 12345}
    assert anon.put("/api/budgets", headers=first, json=edit).status_code == 200
    assert cell(first) == edit
    assert cell(second) == before
    for path in ("/api/mcp-token", "/api/demo-data", "/api/auth/token", "/api/connections"):
        assert anon.post(path, headers=first).status_code == 403


def test_dev_database_enables_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("MONORI_DEMO_MODE", "MONORI_FIXTURE_TARGET", "MONORI_OIDC_REDIRECT_URI"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MONORI_DATABASE_URL", "postgresql://localhost/monori_dev")
    assert demo.writable()


def test_demo_token_must_match_scope(tmp_path: Path) -> None:
    session = db.DemoSession(
        "demo.first", tmp_path / "demo.db", 1, writable=True, expires=float("inf")
    )
    previous = db.demo_scope.set(session)
    try:
        with pytest.raises(HTTPException) as error:
            current_user("demo.second")
        assert error.value.status_code == 401
    finally:
        db.demo_scope.reset(previous)


def test_demo_session_capacity(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MONORI_DEMO_MODE", "rw")
    monkeypatch.setattr(demo, "_MAX_SESSIONS", 1)
    path = tmp_path / "expired.db"
    path.touch()
    expired = db.DemoSession("demo.expired", path, 1, writable=True, expires=0)
    active = db.DemoSession(
        "demo.active", tmp_path / "active.db", 2, writable=True, expires=float("inf")
    )
    sessions = {expired.token: expired, active.token: active}
    monkeypatch.setattr(demo, "_sessions", sessions)
    assert anon.post("/api/auth/demo").status_code == 400
    assert path.exists()
    assert anon.post("/api/auth/demo", headers={"X-Monori-Demo": "1"}).status_code == 503
    assert not path.exists()
    assert sessions == {active.token: active}


def test_append(client: TestClient) -> None:
    original = client.get("/api/auth/me").json()
    assert client.post("/api/demo-data").json()["transfers"] == 72
    assert client.get("/api/auth/me").json() == original
    assert client.post("/api/demo-data").json()["imported"] == 0
    assert len(client.get("/api/snapshot").json()["transactions"]) == 960
    with closing(db.connect()) as c:
        assert c.execute("SELECT count(*) FROM transactions").fetchall()[0][0] == 961
        assert c.execute("SELECT count(*) FROM fns_receipts").fetchall()[0][0] == 4
