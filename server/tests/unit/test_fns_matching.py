# Copyright (c) 2026
"""Exercise receipt matching directly against a small isolated ledger."""

from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, Response, UploadFile

from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db import connect
from monori.server.app.routers import fns_receipts as fns
from monori.server.app.routers.fns_receipts import _revision, _save

USER = AuthenticatedUser(
    7, "test@example.com", "2026-01-01", is_admin=False, last_login=None, default_account_id=None
)
HEADER = "receipt_id,dateTime,operationType,totalSum,ecashTotalSum,user,userInn,retailPlace\n"
PURCHASE = "abc,2026-01-05T05:30:22,1,100,30.01,Cafe,0123,Airport\n"
BATCH = (
    HEADER + PURCHASE + "refund,2026-01-05,2,30.01,30.01,,,\n"
    "cash,2026-01-05,1,99,0,,,\nextra,2026-01-06,1,50,50,,,\n"
).encode()


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use different owner, account and transaction ids to catch accidental joins."""
    path = tmp_path / "ledger.sqlite"
    with closing(connect(path)) as db:
        db.executescript("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at)
            VALUES (7, 'a', 'a', 'test', '2026-01-01'), (9, 'b', 'b', 'test', '2026-01-01');
            INSERT INTO accounts (id,user_id,name) VALUES (10,7,'Card'), (11,9,'Other');
            INSERT INTO transactions (id,date,amount,account_id,hash) VALUES
                (20,'2026-01-05',-3001,10,'a'), (21,'2026-01-05',3001,10,'b'),
                (22,'2026-01-05',-3001,11,'c'), (23,'2026-01-09',-5000,10,'d');
        """)
    monkeypatch.setattr(fns, "conn", lambda: connect(path))


def test_exact_metadata() -> None:
    """Decode the BOM and deduplicate only identical rows, preserving fractional rubles."""
    raw = (HEADER + PURCHASE + PURCHASE).encode("utf-8-sig")
    assert fns.parse_receipts(raw) == {
        "abc": fns.Receipt("abc", "2026-01-05T05:30:22", 10000, -3001, 1, "Cafe", "0123", "Airport")
    }
    assert fns.parse_receipts(BATCH)["refund"] == fns.Receipt(
        "refund", "2026-01-05T00:00:00", 3001, 3001, 2, "", "", ""
    )
    key = "a" * 128
    assert key in fns.parse_receipts((HEADER + PURCHASE.replace("abc", key)).encode())


@pytest.mark.parametrize(
    "row",
    [
        "",
        "abc,invalid",
        PURCHASE.replace("abc", "x" * 129),
        PURCHASE.replace("abc", ""),
        PURCHASE.replace("abc", "a\0b"),
        PURCHASE.replace("abc", "ABC,ABC"),
        PURCHASE.replace("30.01", "100.01"),
        PURCHASE.replace("30.01", "1.001"),
        PURCHASE.replace("30.01", "-1"),
        PURCHASE.replace("Airport", '"Airport'),
        PURCHASE + PURCHASE.replace("Airport", "Port"),
    ],
)
def test_invalid_metadata(row: str) -> None:
    """Do not silently truncate or merge conflicting receipt records."""
    with pytest.raises(HTTPException) as exc:
        fns.parse_receipts((HEADER + row).encode())
    assert exc.value.status_code == 422
    assert exc.value.detail == "Expected a valid receipts.csv from lkdr_parser."


def test_upload_limit() -> None:
    """Allow the maximum inclusive size, but never silently accept a prefix."""
    data = BATCH.ljust(8 * 1024 * 1024, b"\n")
    assert fns.parse_receipts(data) == fns.parse_receipts(BATCH)
    with pytest.raises(HTTPException) as exc:
        fns.upload(USER, UploadFile(BytesIO(data + b"x")))
    assert exc.value.status_code == 413
    assert exc.value.detail == "Choose a CSV smaller than 8 MB."


@pytest.mark.usefixtures("ledger")
def test_preview_and_link_ownership() -> None:
    """Check both signs, a three-day delay, cash and one-to-one manual replacements."""
    expected = fns.Report(4, 2, 0, 1, 0, [2, 2, 2, 3], [0, 0, 0, 0], cash_only=1)
    assert fns.upload(USER, UploadFile(BytesIO(BATCH))) == expected
    assert fns.choices(USER, 20, Response()) == []
    assert fns.upload(USER, UploadFile(BytesIO(BATCH)), commit=True, auto_link=True) == expected
    duplicate = (HEADER + PURCHASE.replace("abc", "copy")).encode()
    assert fns.upload(USER, UploadFile(BytesIO(duplicate))) == fns.Report(1, 0, 0, 0, 1)
    response = Response()
    choices = {e.receipt.key: e for e in fns.choices(USER, 20, response)}
    assert response.headers["Cache-Control"] == "no-store"
    assert set(choices) == {"abc", "cash", "extra"}
    identity = choices["abc"].transaction_uid
    assert choices["abc"] == fns.Choice(
        fns.parse_receipts(BATCH)["abc"], 20, manual=False, transaction_uid=identity
    )
    assert choices["cash"].linked is None
    assert choices["extra"].linked is None
    with pytest.raises(HTTPException) as denied:
        fns.choices(USER, 22, Response())
    assert denied.value.status_code == 404
    assert denied.value.detail == "Transaction not found."
    for key, previous in [("refund", "abc"), ("unknown", "abc"), ("abc", None)]:
        with pytest.raises(HTTPException) as conflict:
            fns.decide(USER, 20, fns.Decision(previous, key, link=True, transaction_uid=identity))
        assert conflict.value.status_code == 409
        assert conflict.value.detail == "Receipt links changed. Reopen the dialog."
    assert (
        fns.decide(USER, 20, fns.Decision("abc", "extra", link=True, transaction_uid=identity))
        is True
    )
    changed = {e.receipt.key: e for e in fns.choices(USER, 20, Response())}
    assert changed["abc"].manual
    assert changed["abc"].linked is None
    assert changed["extra"].manual
    assert changed["extra"].linked == 20
    assert (
        fns.decide(USER, 20, fns.Decision("extra", "extra", link=False, transaction_uid=identity))
        is True
    )
    assert fns.upload(USER, UploadFile(BytesIO(BATCH)), commit=True) == fns.Report(
        0, 0, 3, cash_only=1
    )
    other = fns.choices(USER, 23, Response())[0].transaction_uid
    assert (
        fns.decide(USER, 23, fns.Decision(None, "extra", link=True, transaction_uid=other)) is True
    )
    assert all(e.linked is None for e in fns.choices(USER, 20, Response()))
    assert fns.upload(USER, UploadFile(BytesIO(duplicate))) == fns.Report(
        1, 1, 0, 0, 0, [1] * 4, [0] * 4
    )


@pytest.mark.usefixtures("ledger")
def test_stale_snapshot_and_reimport() -> None:
    """No import may overwrite concurrent decisions or changed ledger data."""
    with closing(fns.conn()) as db:
        with pytest.raises(HTTPException) as missing:
            _revision(db, 100)
        assert missing.value.status_code == 404
        rev = _revision(db, USER.id)
        with pytest.raises(HTTPException) as stale:
            _save(db, USER.id, rev + 1, {}, {"abc": fns.Entry(fns.parse_receipts(BATCH)["abc"])})
        assert stale.value.status_code == 409
    assert fns.upload(USER, UploadFile(BytesIO(BATCH)), commit=True).new == 4
    assert all(e.linked is None for e in fns.choices(USER, 20, Response()))
    with pytest.raises(HTTPException) as conflict:
        fns.upload(USER, UploadFile(BytesIO(BATCH.replace(b"Cafe", b"Restaurant"))))
    assert conflict.value.status_code == 409
    with closing(fns.conn()) as db, pytest.raises(HTTPException) as changed:
        _save(db, USER.id, rev, {}, {"abc": fns.Entry(fns.parse_receipts(BATCH)["abc"])})
    assert changed.value.status_code == 409


@pytest.mark.usefixtures("ledger")
def test_competing_receipts_and_unmatched_amounts() -> None:
    """Two different receipt IDs cannot claim one transaction even across imports."""
    batch = (
        HEADER
        + PURCHASE
        + PURCHASE.replace("abc", "other")
        + PURCHASE.replace("abc", "new").replace("30.01", "10")
        + PURCHASE.replace("abc", "missing").replace("30.01", "11")
    ).encode()
    assert fns.upload(USER, UploadFile(BytesIO(batch)), commit=True) == fns.Report(
        4, 0, 0, 2, 2, [2] * 4, [2] * 4
    )
    assert fns.upload(USER, UploadFile(BytesIO((HEADER + PURCHASE).encode()))) == fns.Report(
        0, 0, 0, 1, 0, [1] * 4, [1] * 4
    )
