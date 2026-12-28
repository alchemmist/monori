# Copyright (c) 2026
"""Verify isolation, publication and refusal for the browser credential pool."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import psycopg
import pytest

from monori.server.fixtures.browser import provision
from monori.server.fixtures.postgres import RefusedError, seed
from monori.server.fixtures.story import generate
from monori.server.fixtures.tests.postgres import sign_in

_ORIGIN = "http://127.0.0.1:8123"


@pytest.mark.usefixtures("password")
def test_fresh_pool(tmp_path: Path, pg_target: str) -> None:
    pool = tmp_path / "private"
    with psycopg.connect(pg_target) as db:
        db.execute("DROP SCHEMA public CASCADE")
        db.execute("CREATE SCHEMA public")
    provision(pool, _ORIGIN, 2)
    assert pool.stat().st_mode & 0o777 == 0o700
    files = sorted(pool.iterdir())
    assert len(files) == 2
    assert all(f.stat().st_mode & 0o777 == 0o600 for f in files)
    first, second = (json.loads(f.read_text()) for f in files)
    assert first["fingerprint"] == second["fingerprint"] == generate().fingerprint()
    assert first["origin"] == second["origin"] == _ORIGIN
    assert first["email"] != second["email"]
    assert first["password"] != second["password"]
    assert set(first["ids"]) == {"purchase.pending", "groceries.2026-06-15"}
    client = sign_in(first["email"].split("@")[0], first["password"])
    key = "purchase.pending"
    for record, expected in [(first, 200), (second, 404)]:
        response = client.patch(
            f"/api/transactions/{record['ids'][key]}", json={"comment": "first copy only"}
        )
        assert response.status_code == expected
    retry = sign_in(second["email"].split("@")[0], second["password"])
    ledger = retry.get("/api/snapshot").json()
    assert (
        next(t["comment"] for t in ledger["transactions"] if t["id"] == second["ids"][key])
        == "For Mum 🌷"
    )
    with pytest.raises(RefusedError, match="must not exist"):
        provision(pool, _ORIGIN, 1)


@pytest.mark.usefixtures("password")
def test_no_partial_pool(tmp_path: Path) -> None:
    before = set(tmp_path.iterdir())
    pool = tmp_path / "pool"
    for url in ("https://example.invalid", "http://127.0.0.1:8123/path", "http://localhost:8123"):
        with pytest.raises(RefusedError, match="loopback"):
            provision(pool, url, 1)
    with pytest.raises(RefusedError, match="empty disposable cluster"):
        provision(pool, _ORIGIN, 2)
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_concurrent_attempts_and_reviewer(
    tmp_path: Path, pg_target: str, password: str, order: tuple[int, int]
) -> None:
    with psycopg.connect(pg_target) as db:
        db.execute("DROP SCHEMA public CASCADE")
        db.execute("CREATE SCHEMA public")
    pool = tmp_path / "attempts"
    provision(pool, _ORIGIN, 3)
    key = "purchase.pending"
    reviewer = seed(generate(), password, name="reviewer")
    accounts = [("reviewer", password, reviewer.ids[key])]
    for path in sorted(pool.iterdir()):
        record = json.loads(path.read_text())
        accounts.append((record["email"].split("@")[0], record["password"], record["ids"][key]))
    assert len({tx for _, _, tx in accounts}) == 4
    ready = Barrier(2, timeout=15)

    def edit(worker: int) -> None:
        name, secret, tx = accounts[worker + 1]
        client = sign_in(name, secret)
        ready.wait()
        response = client.patch(f"/api/transactions/{tx}", json={"comment": f"worker {worker}"})
        assert response.status_code == 200

    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(edit, order))
    # Reauthenticate in reverse order. A retry and the manual reviewer must
    # both see the original purchase; neither should inherit a worker's edit.
    expected = ["For Mum 🌷", "worker 0", "worker 1", "For Mum 🌷"]
    for (name, secret, tx), comment in reversed(list(zip(accounts, expected, strict=True))):
        rows = sign_in(name, secret).get("/api/snapshot").json()["transactions"]
        assert [row["comment"] for row in rows if row["id"] == tx] == [comment]
