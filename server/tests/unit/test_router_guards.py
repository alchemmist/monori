# Copyright (c) 2026
"""Directly drive router helpers against real SQLite for internal guards."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif(
    "MONORI_TEST_CLUSTER" in os.environ, reason="SQLite connector guards only"
)

import monori.server.app.db as dbmod
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.routers.auth_router import create_user, patch_me
from monori.server.app.routers.groups import GroupBody, GroupPatch, create_group, patch_group
from monori.server.app.routers.sync_progress import Counters, checkpoint


def _tmp_db(tmp_path: Path) -> sqlite3.Connection:
    return dbmod.connect(str(tmp_path / "t.db"))


def _user(db: sqlite3.Connection, email: str = "u@e.co") -> AuthenticatedUser:
    db.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES (?,?,'h','t')",
        (email, email),
    )
    row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    assert row is not None
    return AuthenticatedUser(
        id=int(row["id"]),
        email=str(row["email"]),
        created_at=str(row["created_at"]),
        is_admin=False,
        last_login=None,
        default_account_id=None,
    )


def test_create_user_survives_a_row_that_disappears_mid_transaction(
    tmp_path: Path,
) -> None:
    db = _tmp_db(tmp_path)
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute(
        """
        CREATE TRIGGER erase_new_user AFTER INSERT ON accounts
        WHEN EXISTS (SELECT 1 FROM users u WHERE u.id = new.user_id)
        BEGIN
            DELETE FROM users WHERE id = new.user_id;
        END
        """
    )
    with pytest.raises(RuntimeError, match="created user was not found"):
        create_user(db, "victim@example.com", "long-password", commit=False)


def test_patch_me_rejects_a_user_vanishing_under_the_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _tmp_db(tmp_path)
    user = _user(db)
    db.execute(
        f"""
        CREATE TRIGGER erase_patched_user AFTER UPDATE ON users
        WHEN new.id = {user.id}
        BEGIN
            DELETE FROM users WHERE id = new.id;
        END
        """
    )
    db.commit()
    db.close()
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "t.db"))
    with pytest.raises(RuntimeError, match="updated user was not found"):
        patch_me(
            __import__(
                "monori.server.app.routers.auth_router", fromlist=["MePatch"]
            ).MePatch(),
            user,
        )


def test_group_kinds_are_rejected_when_the_seed_types_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _tmp_db(tmp_path)
    user = _user(db)
    db.execute("DELETE FROM category_group_types")
    db.commit()
    db.close()
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "t.db"))
    with pytest.raises(HTTPException) as exc:
        create_group(GroupBody(name="Nope", kind="expense"), user)
    assert (exc.value.status_code, exc.value.detail) == (
        400,
        "kind must be 'income', 'expense', or 'goal'",
    )


def test_group_patch_rejects_unseeded_kinds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _tmp_db(tmp_path)
    user = _user(db)
    db.commit()
    db.close()
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "t.db"))
    created = create_group(GroupBody(name="Goals", kind="goal"), user)
    with closing(_tmp_db(tmp_path)) as c:
        c.execute("DELETE FROM category_group_types WHERE type=?", ("income",))
        c.commit()
    with pytest.raises(HTTPException) as exc:
        patch_group(created.id, GroupPatch(name="Goals", kind="income"), user)
    assert (exc.value.status_code, exc.value.detail) == (
        400,
        "kind must be 'income', 'expense', or 'goal'",
    )


def test_checkpoint_refuses_a_stale_attempt_token(tmp_path: Path) -> None:
    db = _tmp_db(tmp_path)
    with pytest.raises(HTTPException) as exc:
        checkpoint(
            db,
            "token-that-matches-no-attempt",
            Counters(
                stage="running",
                source_count=0,
                committed_sources=0,
                inserted=0,
                skipped=0,
            ),
        )
    assert exc.value.status_code == 409
