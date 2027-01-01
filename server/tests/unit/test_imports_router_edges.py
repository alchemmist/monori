# Copyright (c) 2026
"""
Pin the contracts of the import router's small helpers.

``_owned_account`` must scope ownership checks to the requesting user,
``_parse_or_400`` must convert both workbook and pydantic failures into a plain
400 with the original message, and the two error serializers must carry every
source field into the wire response.
"""

import sqlite3
from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from monori.server.app import routers
from monori.server.app.db import schema_sql
from monori.server.app.importer import ParseError
from monori.server.app.routers.imports import (
    _owned_account,
    _parse_or_400,
    _serialize_parse_error,
    _serialize_workbook_error,
)
from monori.server.app.workbook.models import WorkbookParseError
from monori.server.app.workbook.sheet_values import WorkbookError


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(schema_sql())
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (1, 'a@example.com', 'a@example.com', 'hash', '2026-01-01'),"
        " (2, 'b@example.com', 'b@example.com', 'hash', '2026-01-01')"
    )
    c.execute("INSERT INTO accounts (id, user_id, name) VALUES (11, 1, 'A'), (12, 2, 'B')")
    try:
        yield c
    finally:
        c.close()


def test_owned_account_is_true_only_for_the_callers_own_rows(db: sqlite3.Connection) -> None:
    assert _owned_account(db, 11, 1) is True
    assert _owned_account(db, 12, 2) is True


def test_owned_account_is_false_for_foreign_missing_or_omitted_ids(
    db: sqlite3.Connection,
) -> None:
    assert _owned_account(db, 12, 1) is False
    assert _owned_account(db, 11, 2) is False
    assert _owned_account(db, 999, 1) is False
    assert _owned_account(db, None, 1) is False


def test_parse_or_400_wraps_workbook_errors_with_the_original_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SpecificWorkbookError(WorkbookError):
        pass

    def _raise(data: bytes) -> None:  # noqa: ARG001
        msg = "workbook exploded"
        raise _SpecificWorkbookError(msg)

    monkeypatch.setattr(routers.imports, "parse_workbook", _raise)
    with pytest.raises(HTTPException) as err:
        _parse_or_400(b"irrelevant")
    assert err.value.status_code == 400
    assert err.value.detail == "workbook exploded"


def test_parse_or_400_wraps_validation_errors_with_the_original_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[str] = []

    def _raise(data: bytes) -> None:  # noqa: ARG001
        try:
            TypeAdapter(int).validate_python("bad")
        except ValidationError as exc:
            captured.append(str(exc))
            raise

    monkeypatch.setattr(routers.imports, "parse_workbook", _raise)
    with pytest.raises(HTTPException) as err:
        _parse_or_400(b"irrelevant")
    assert err.value.status_code == 400
    assert err.value.detail == captured[0]


def test_serialize_parse_error_carries_every_field() -> None:
    response = _serialize_parse_error(ParseError(line=7, error="bad amount", raw="a,1.5,c"))
    assert (response.line, response.error, response.raw) == (7, "bad amount", "a,1.5,c")


def test_serialize_workbook_error_carries_every_field() -> None:
    response = _serialize_workbook_error(WorkbookParseError(row=3, error="no currency"))
    assert (response.row, response.error) == (3, "no currency")


def test_parse_or_400_passes_the_upload_bytes_through_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = object()
    captured: list[bytes] = []

    def _identity(data: bytes) -> object:
        captured.append(data)
        return marker

    monkeypatch.setattr(routers.imports, "parse_workbook", _identity)
    assert _parse_or_400(b"raw-bytes-37") is marker
    assert captured == [b"raw-bytes-37"]
