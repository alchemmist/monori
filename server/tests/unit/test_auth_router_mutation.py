# Copyright (c) 2026
"""
Directly pin the auth router rules that the higher-level suite only grazes.

The email shape guard, whether a fresh account commits its own rows, and what
a login records each hide a boolean or a constant an earlier draft got subtly
wrong without any higher-level request test noticing.
"""

import re
from pathlib import Path

import pytest

from monori.server.app.db import connect
from monori.server.app.routers.auth_router import (
    _valid_email,
    create_user,
    record_login,
)

VALID_EMAILS = [
    "a@b.co",
    "user.name+tag@Gmail.com",
    "a@b.c",
    "x" * 249 + "@y.co",
    "x" * 127 + "." + "y" * 120 + "@y.co",
]
INVALID_EMAILS = [
    "",
    "no-at-sign",
    "a@b",
    "a b@c.co",
    "a@b..co",
    "x@" + "y" * 250 + ".com",
]


@pytest.mark.parametrize("email", VALID_EMAILS)
def test_valid_emails_are_accepted(email: str) -> None:
    """
    Accept a real address, including a 254-character one and a dotted alias.

    A Gmail local part keeps its dots for display, so the guard must not
    reject the longer forms a real mailbox actually uses.
    """
    assert _valid_email(email) is True


@pytest.mark.parametrize("email", INVALID_EMAILS)
def test_malformed_emails_are_rejected(email: str) -> None:
    """
    Reject one defect per input: empty, no at-sign, no dot, a space, a double.

    label, or one character past the 254-character ceiling.
    """
    assert _valid_email(email) is False


def test_email_length_boundary_is_inclusive() -> None:
    """
    Treat 254 characters as the inclusive ceiling and 255 as the first reject.

    Pinning both neighbours keeps the comparison from sliding one either way
    or decaying into a length-only check.
    """
    assert _valid_email("x" * 248 + "@y.co") is True
    assert _valid_email("x" * 249 + "@y.co") is True
    assert _valid_email("x" * 250 + "@y.co") is False


def test_commit_false_leaves_the_new_user_uncommitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Stage a user without committing so a caller can wrap it in a transaction.

    A separate connection sees nothing until the owner commits, proving the
    commit is conditional rather than always performed.
    """
    monkeypatch.delenv("MONORI_SSO_ONLY_USER_IDS", raising=False)
    database = tmp_path / "auth.db"
    writer = connect(database)
    reader = connect(database)
    try:
        created = create_user(writer, "caller@example.com", "password123", commit=False)
        assert created.email == "caller@example.com"
        assert reader.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        writer.commit()
        assert reader.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    finally:
        reader.close()
        writer.close()


def test_record_login_stamps_a_precise_utc_login(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Audit a login and refresh the timestamp to whole-second UTC form.

    A non-admin signer stays a non-admin, so a broken format string, a null
    clock, or a flipped admin test would each change an observable value.
    """
    monkeypatch.delenv("MONORI_ADMIN_EMAILS", raising=False)
    connection = connect(tmp_path / "login.db")
    try:
        inserted = connection.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES ('signin@example.com', 'signin@example.com', 'h', 't')",
        )
        assert inserted.lastrowid is not None
        uid = inserted.lastrowid
        connection.commit()
        record_login(connection, uid, "signin@example.com")
        connection.commit()
        stored = connection.execute("SELECT last_login FROM users WHERE id=?", (uid,)).fetchone()
        assert isinstance(stored[0], str)
        assert re.fullmatch(r"\d\d\d\d-\d\d-\d\dT\d\d:\d\d:\d\d", stored[0])
        events = connection.execute(
            "SELECT kind, created_at FROM activity_events WHERE user_id=?",
            (uid,),
        ).fetchall()
        assert [tuple(event) for event in events] == [("login", stored[0])]
        is_admin = connection.execute("SELECT is_admin FROM users WHERE id=?", (uid,)).fetchone()[0]
        assert is_admin == 0
    finally:
        connection.close()


def test_record_login_grants_admin_only_to_allowlisted_email(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Grant admin, exactly the value one, to a signer on the allowlist.

    Membership is matched on the canonical address, so the test proves the
    gate is neither inverted nor widened to admit everyone.
    """
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", "Root@Example.com")
    connection = connect(tmp_path / "admin.db")
    try:
        inserted = connection.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES ('root@example.com', 'root@example.com', 'h', 't')",
        )
        assert inserted.lastrowid is not None
        uid = inserted.lastrowid
        connection.commit()
        record_login(connection, uid, "root@example.com")
        connection.commit()
        granted = connection.execute("SELECT is_admin FROM users WHERE id=?", (uid,)).fetchone()[0]
        assert granted == 1
    finally:
        connection.close()


def test_record_login_admits_a_canonical_alias_and_rejects_an_outsider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Match the admin gate on the canonical address, not the literal one passed in.

    A dotted Gmail alias that canonicalises onto the allowlist is admitted
    while an unrelated address stays a plain user.
    """
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", "rot@gmail.com")
    connection = connect(tmp_path / "alias.db")
    try:
        outsider = connection.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES ('mallory@example.com', 'mallory@example.com', 'h', 't')",
        )
        alias = connection.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES ('r.o.t@gmail.com', 'rot@gmail.com', 'h', 't')",
        )
        assert outsider.lastrowid is not None
        assert alias.lastrowid is not None
        connection.commit()
        record_login(connection, outsider.lastrowid, "mallory@example.com")
        record_login(connection, alias.lastrowid, "r.o.t@gmail.com")
        connection.commit()
        rows = connection.execute("SELECT email, is_admin FROM users ORDER BY id").fetchall()
        assert [tuple(row) for row in rows] == [
            ("mallory@example.com", 0),
            ("r.o.t@gmail.com", 1),
        ]
    finally:
        connection.close()
