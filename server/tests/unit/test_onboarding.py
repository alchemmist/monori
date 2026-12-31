# Copyright (c) 2026
"""
Check progress invariants independently of HTTP and the financial snapshot.
"""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from monori.server.app import db
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.routers.onboarding import Progress, _owner, read_progress, save_progress


def test_progress_owner_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    user = AuthenticatedUser(
        7,
        "test@example.com",
        "2026-01-01",
        is_admin=False,
        last_login=None,
        default_account_id=None,
    )
    monkeypatch.delenv("MONORI_ONBOARDING", raising=False)
    with pytest.raises(HTTPException) as disabled:
        _owner(user, 7)
    assert (disabled.value.status_code, disabled.value.detail) == (409, "onboarding is disabled")
    monkeypatch.setenv("MONORI_ONBOARDING", "1")
    with pytest.raises(HTTPException) as changed:
        _owner(user, 8)
    assert (changed.value.status_code, changed.value.detail) == (
        403,
        "Account changed. Reload onboarding.",
    )
    assert _owner(user, 7) == 7


def test_progress_status() -> None:
    for step, completed, skipped in ((6, False, False), (5, True, False), (6, True, True)):
        with pytest.raises(
            ValidationError, match="Completed progress requires step 6 and cannot be skipped"
        ):
            Progress(revision=1, step=step, completed=completed, skipped=skipped)


def test_progress_revisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_DATABASE_URL", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "wizard.db"))
    with closing(db.connect()) as database:
        database.execute(
            "INSERT INTO users (id,email,email_canonical,password_hash,created_at) "
            "VALUES (7,'user@example.com','user@example.com','disabled','2026-01-01')"
        )
        database.commit()
    response = Response()
    start = read_progress(7, response)
    assert start == Progress(revision=0, step=0, completed=False, skipped=False)
    assert response.headers["Cache-Control"] == "no-store"
    paused = replace(start, step=4, skipped=True)
    assert save_progress(7, paused) == replace(paused, revision=1)
    assert read_progress(7, Response()) == replace(paused, revision=1)
    done = Progress(revision=1, step=6, completed=True, skipped=False)
    assert save_progress(7, done) == replace(done, revision=2)
    for stale in (start, done):
        with pytest.raises(HTTPException) as conflict:
            save_progress(7, stale)
        assert (conflict.value.status_code, conflict.value.detail) == (
            409,
            "Onboarding changed. Reload progress.",
        )
    assert read_progress(7, Response()) == replace(done, revision=2)
    limit = 2**53 - 1
    with closing(db.connect()) as database:
        database.execute("UPDATE onboarding_progress SET revision = ?", (limit - 1,))
        database.commit()
    last = replace(start, revision=limit)
    assert save_progress(7, replace(start, revision=limit - 1)) == last
    with pytest.raises(HTTPException) as exhausted:
        save_progress(7, last)
    assert (exhausted.value.status_code, exhausted.value.detail) == (
        409,
        "Onboarding revision limit reached.",
    )
    assert read_progress(7, Response()) == last
