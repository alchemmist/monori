# Copyright (c) 2026
"""
Pin the database-row to user mapping and the demo-scope token resolution.

A row whose columns are retyped or swapped must fail loudly with the offending
column named, and a demo session must resolve its user through the scope user id
without ever consulting the JWT payload.
"""

from pathlib import Path

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
from monori.server.app.auth import _user_from_row, current_user, user_by_id
from monori.server.app.db_records import RowTypeError, RowValueError
from monori.server.app.security import create_access_token

FULL_ROW = {
    "id": 5,
    "email": "user@example.com",
    "created_at": "2026-01-01T00:00:00",
    "is_admin": 0,
    "last_login": None,
    "default_account_id": None,
}


def test_row_maps_every_field_with_null_optionals() -> None:
    user = _user_from_row(FULL_ROW)
    assert user.id == 5
    assert user.email == "user@example.com"
    assert user.created_at == "2026-01-01T00:00:00"
    assert user.is_admin is False
    assert user.last_login is None
    assert user.default_account_id is None


def test_row_maps_admin_flag_and_present_optionals() -> None:
    user = _user_from_row(
        {
            **FULL_ROW,
            "is_admin": 1,
            "last_login": "2026-02-02T10:00:00",
            "default_account_id": 9,
        }
    )
    assert user.is_admin is True
    assert user.last_login == "2026-02-02T10:00:00"
    assert user.default_account_id == 9


# All six columns so every db_* call site in the mapping is exercised with a
# bad type, and the error text must quote the column verbatim: renamed,
# upper-cased or dropped error keys are contract violations.
@pytest.mark.parametrize(
    ("column", "value", "kind", "got"),
    [
        ("id", "5", "int", "str"),
        ("email", 1.5, "str", "float"),
        ("created_at", 1.5, "str", "float"),
        ("is_admin", "1", "int", "str"),
        ("last_login", 1.5, "str", "float"),
        ("default_account_id", 1.5, "int", "float"),
    ],
)
def test_wrong_column_type_names_the_column(
    column: str, value: str | float, kind: str, got: str
) -> None:
    with pytest.raises(RowTypeError) as err:
        _user_from_row({**FULL_ROW, column: value})
    article = "an" if kind == "int" else "a"
    assert str(err.value) == f"SQL column {column!r} must be {article} {kind}, got {got}"


@pytest.fixture
def two_users(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dbmod.DatabaseConnection:
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "auth.db"))
    c = dbmod.connect()
    for email in ("first@example.com", "second@example.com"):
        c.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES (?, ?, 'x', '2026-01-01T00:00:00')",
            (email, email),
        )
    c.commit()
    yield c
    c.close()


@pytest.mark.usefixtures("two_users")
def test_user_by_id_selects_the_requested_user() -> None:
    assert user_by_id(1).email == "first@example.com"
    assert user_by_id(2).email == "second@example.com"


@pytest.mark.usefixtures("two_users")
def test_unknown_user_id_is_a_401() -> None:
    with pytest.raises(HTTPException) as err:
        user_by_id(999)
    assert err.value.status_code == 401


def test_demo_scope_resolves_the_scope_user_without_jwt_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "auth.db"))
    c = dbmod.connect()
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('demo@example.com', 'demo@example.com', 'x', '2026-01-01T00:00:00')"
    )
    c.commit()
    c.close()
    session = dbmod.DemoSession(
        token="demo-ticket",
        path=tmp_path / "auth.db",
        user_id=1,
        writable=False,
        expires=0.0,
    )
    previous = dbmod.demo_scope.set(session)
    try:
        user = current_user("demo-ticket")
    finally:
        dbmod.demo_scope.reset(previous)
    assert user.id == 1
    assert user.email == "demo@example.com"


@pytest.mark.usefixtures("two_users")
def test_regular_token_still_routes_through_jwt_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MONORI_SSO_ONLY_USER_IDS", raising=False)
    user = current_user(create_access_token(2))
    assert user.id == 2
    assert user.email == "second@example.com"
