# Copyright (c) 2026
import re
import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

from monori.server.app.admin import (
    admin_emails,
    admin_user,
    feature_from_path,
    record_api_usage,
    user_id_from_auth_header,
)
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.security import create_access_token


def test_admin_emails_parses_and_normalizes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", " Boss@Example.com , , second@e.co ")
    assert admin_emails() == {"boss@example.com", "second@e.co"}


def test_admin_emails_empty_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_ADMIN_EMAILS", raising=False)
    assert admin_emails() == set()


def test_admin_user_rejects_non_admin() -> None:
    user = AuthenticatedUser(
        1,
        "u@example.com",
        "2026-01-01",
        is_admin=False,
        last_login=None,
        base_currency="RUB",
        default_account_id=None,
    )
    with pytest.raises(HTTPException) as e:
        admin_user(user)
    assert e.value.status_code == 403


def test_admin_user_passes_admin_through() -> None:
    user = AuthenticatedUser(
        1,
        "u@example.com",
        "2026-01-01",
        is_admin=True,
        last_login=None,
        base_currency="RUB",
        default_account_id=None,
    )
    assert admin_user(user) is user


@pytest.mark.parametrize(
    ("path", "feature"),
    [
        ("/api/transactions", "transactions"),
        ("/api/transactions/5", "transactions"),
        ("/api/snapshot", "snapshot"),
        ("/api/import/workbook/preview", "import"),
        ("/api/auth/token", None),
        ("/api/", None),
        ("/api", None),
        ("/assets/app.js", None),
        ("/", None),
        ("api/transactions", None),
    ],
)
def test_feature_from_path(path: str, feature: str | None) -> None:
    assert feature_from_path(path) == feature


def test_user_id_from_auth_header_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    token = create_access_token(42)
    assert user_id_from_auth_header(f"Bearer {token}") == 42
    assert user_id_from_auth_header(f"bearer {token}") == 42


@pytest.mark.parametrize(
    "header",
    [None, "", "Basic abc", "Bearer not-a-jwt"],
)
def test_user_id_from_auth_header_rejects_bad_headers(
    monkeypatch: pytest.MonkeyPatch,
    header: str | None,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    assert user_id_from_auth_header(header) is None


_IGNORED_REQUEST_ERROR = "conn() must not be opened for ignored requests"


class _CountingConn:
    """SQLite connection wrapper that counts open and close calls."""

    def __init__(self, path: str) -> None:
        self.opened = 1
        self.closed = 0
        self._conn = sqlite3.connect(path)

    def execute(
        self,
        sql: str,
        params: tuple[int | str, ...] = (),
    ) -> sqlite3.Cursor:
        return self._conn.execute(sql, params)

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self.closed += 1
        self._conn.close()


class _UsageDb:
    """File-backed feature_usage fixture mirroring the per-request conn()/close() cycle."""

    def __init__(self, path: Path) -> None:
        self._path = str(path)
        keeper = self.connect()
        keeper.executescript(
            "CREATE TABLE users (id INTEGER PRIMARY KEY);"
            "INSERT INTO users (id) VALUES (7);"
            "CREATE TABLE feature_usage ("
            "  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,"
            "  feature TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,"
            "  PRIMARY KEY (user_id, feature, day));",
        )
        keeper.commit()
        keeper.close()

    def add_user(self, user_id: int) -> None:
        connection = self.connect()
        try:
            connection.execute("INSERT INTO users (id) VALUES (?)", (user_id,))
            connection.commit()
        finally:
            connection.close()

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def counting_connect(self) -> _CountingConn:
        return _CountingConn(self._path)

    def rows(self) -> list[tuple[int, str, str, int]]:
        connection = self.connect()
        try:
            cursor = connection.execute(
                "SELECT user_id, feature, day, count FROM feature_usage ORDER BY feature, day"
            )
            return list(cursor.fetchall())
        finally:
            connection.close()


_LOCAL_TZ = timezone(timedelta(hours=3))


def _freeze_clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    """Patch ``admin.datetime`` so naive ``now()`` uses ``_LOCAL_TZ`` and ``now(UTC)`` uses UTC."""

    class _Clock:
        @staticmethod
        def now(tz: timezone | None = None) -> datetime:
            if tz is None:
                return instant.astimezone(_LOCAL_TZ)
            return instant.astimezone(tz)

    monkeypatch.setattr("monori.server.app.admin.datetime", _Clock)


def test_record_api_usage_counts_first_hit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    db = _UsageDb(tmp_path / "usage.db")
    monkeypatch.setattr("monori.server.app.admin.conn", db.connect)
    _freeze_clock(monkeypatch, datetime(2026, 3, 4, 12, 0, tzinfo=UTC))
    token = create_access_token(7)

    record_api_usage("/api/transactions/5", f"Bearer {token}")

    rows = db.rows()
    assert len(rows) == 1
    user_id, feature, day, count = rows[0]
    assert user_id == 7
    assert feature == "transactions"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
    assert count == 1


def test_record_api_usage_stamps_day_in_utc(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    db = _UsageDb(tmp_path / "usage.db")
    monkeypatch.setattr("monori.server.app.admin.conn", db.connect)
    captured: list[timezone | None] = []
    frozen = datetime(2026, 3, 4, 23, 30, tzinfo=UTC)

    class _Clock:
        @staticmethod
        def now(tz: timezone | None = None) -> datetime:
            captured.append(tz)
            if tz is None:
                return frozen.astimezone(_LOCAL_TZ)
            return frozen.astimezone(tz)

    monkeypatch.setattr("monori.server.app.admin.datetime", _Clock)
    token = create_access_token(7)

    record_api_usage("/api/snapshot", f"Bearer {token}")

    assert captured == [UTC]
    assert db.rows() == [(7, "snapshot", "2026-03-04", 1)]


def test_record_api_usage_increments_same_day_bucket(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    db = _UsageDb(tmp_path / "usage.db")
    monkeypatch.setattr("monori.server.app.admin.conn", db.connect)
    _freeze_clock(monkeypatch, datetime(2026, 3, 4, 12, 0, tzinfo=UTC))
    token = create_access_token(7)

    record_api_usage("/api/transactions", f"Bearer {token}")
    record_api_usage("/api/transactions/9", f"Bearer {token}")

    rows = db.rows()
    assert len(rows) == 1
    assert rows[0][3] == 2


def test_record_api_usage_separates_features_and_users(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    db = _UsageDb(tmp_path / "usage.db")
    db.add_user(8)
    monkeypatch.setattr("monori.server.app.admin.conn", db.connect)
    _freeze_clock(monkeypatch, datetime(2026, 3, 4, 12, 0, tzinfo=UTC))
    token7 = create_access_token(7)
    token8 = create_access_token(8)

    record_api_usage("/api/transactions", f"Bearer {token7}")
    record_api_usage("/api/snapshot", f"Bearer {token7}")
    record_api_usage("/api/transactions", f"Bearer {token8}")

    rows = db.rows()
    assert [(r[0], r[1], r[3]) for r in rows] == [
        (7, "snapshot", 1),
        (7, "transactions", 1),
        (8, "transactions", 1),
    ]


@pytest.mark.parametrize(
    ("path", "header"),
    [
        ("/api/auth/token", "Bearer anything"),
        ("/assets/app.js", "Bearer anything"),
        ("/api/transactions", None),
        ("/api/transactions", "Basic nope"),
    ],
)
def test_record_api_usage_ignores_untracked_and_anonymous(
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    header: str | None,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    calls: list[str] = []

    def _boom() -> sqlite3.Connection:
        calls.append(path)
        raise AssertionError(_IGNORED_REQUEST_ERROR)

    monkeypatch.setattr("monori.server.app.admin.conn", _boom)

    record_api_usage(path, header)

    assert calls == []


def test_record_api_usage_closes_connection_after_counting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "unit-test-secret-0123456789abcdef")
    db = _UsageDb(tmp_path / "usage.db")
    created: list[_CountingConn] = []

    def _factory() -> _CountingConn:
        connection = db.counting_connect()
        created.append(connection)
        return connection

    monkeypatch.setattr("monori.server.app.admin.conn", _factory)
    _freeze_clock(monkeypatch, datetime(2026, 3, 4, 12, 0, tzinfo=UTC))
    token = create_access_token(7)

    record_api_usage("/api/transactions", f"Bearer {token}")
    record_api_usage("/api/transactions/9", f"Bearer {token}")

    assert [c.opened for c in created] == [1, 1]
    assert [c.closed for c in created] == [1, 1]
    assert db.rows() == [(7, "transactions", "2026-03-04", 2)]
