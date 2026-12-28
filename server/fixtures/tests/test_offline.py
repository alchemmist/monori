# Copyright (c) 2026
"""Offline visual and sync setup must not adopt a pre-existing SQLite user."""

import json
from contextlib import closing
from pathlib import Path

import pytest

from monori.server.app.db import connect
from monori.server.app.security import verify_password
from monori.server.fixtures.offline import prepare_offline
from monori.server.fixtures.postgres import RefusedError


@pytest.mark.parametrize("visual", [True, False])
def test_offline_copies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, visual: bool) -> None:
    path = tmp_path / "app.db"
    monkeypatch.setenv("MONORI_DATABASE_URL", "unexpected")
    with pytest.raises(RefusedError):
        prepare_offline(path, visual=visual)
    assert not path.exists()
    monkeypatch.delenv("MONORI_DATABASE_URL")
    copies = [json.loads(line) for line in prepare_offline(path, visual=visual)]
    count = 8 if visual else 4
    assert len({c["email"] for c in copies}) == count
    with closing(connect(path)) as db:
        users = db.execute("SELECT email,password_hash,is_admin FROM users ORDER BY id").fetchall()
        for row, copy in zip(users, copies, strict=True):
            assert row[0] == copy["email"]
            assert verify_password(str(row[1]), copy["password"])
            assert not row[2]
        assert db.execute("SELECT count(*) FROM accounts").fetchone()[0] == 2 * count
        assert db.execute("SELECT count(*) FROM transactions").fetchone()[0] == (
            16 * count if visual else 0
        )
        assert db.execute("SELECT count(*) FROM bank_connections").fetchone()[0] == 0
    with pytest.raises(RefusedError, match="existing ledger"):
        prepare_offline(path, visual=visual)
