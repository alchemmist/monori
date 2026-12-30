# Copyright (c) 2026
"""Exercise the browser contract on a private database."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from monori.server.app import db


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


def test_append(client: TestClient) -> None:
    original = client.get("/api/auth/me").json()
    assert client.post("/api/demo-data").json()["transfers"] == 72
    assert client.get("/api/auth/me").json() == original
    assert client.post("/api/demo-data").json()["imported"] == 0
    assert len(client.get("/api/snapshot").json()["transactions"]) == 960
    with closing(db.connect()) as c:
        assert c.execute("SELECT count(*) FROM transactions").fetchall()[0][0] == 961
        assert c.execute("SELECT count(*) FROM fns_receipts").fetchall()[0][0] == 4
