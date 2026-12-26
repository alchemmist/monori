# Copyright (c) 2026
"""Exercise receipt matching directly against a small isolated ledger."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import HTTPException, Response

from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db import connect
from monori.server.app.fns import Receipt
from monori.server.app.routers import fns_receipts as fns
from monori.server.app.routers.fns_receipts import _revision, _save

USER = AuthenticatedUser(
    7,
    "test@example.com",
    "2026-01-01",
    is_admin=False,
    last_login=None,
    base_currency="RUB",
    default_account_id=None,
)
PURCHASE = Receipt("abc", "2026-01-05T05:30:22", 10000, -3001, 1, "Cafe", "0123", "Airport")
BATCH = [
    PURCHASE,
    Receipt("refund", "2026-01-05T00:00:00", 3001, 3001, 2, "", "", ""),
    Receipt("cash", "2026-01-05T00:00:00", 9900, 0, 1, "", "", ""),
    Receipt("extra", "2026-01-06T00:00:00", 5000, -5000, 1, "", "", ""),
]


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use different owner, account and transaction ids to catch accidental joins."""
    path = tmp_path / "ledger.sqlite"
    with closing(connect(path)) as db:
        db.executescript("""
            INSERT INTO users (id, email, email_canonical, password_hash, created_at)
            VALUES (7, 'a', 'a', 'test', '2026-01-01'), (9, 'b', 'b', 'test', '2026-01-01');
            INSERT INTO accounts (id,user_id,name) VALUES (10,7,'Card'), (11,9,'Other');
            INSERT INTO transactions (id,date,amount,account_id,hash,currency,base_amount) VALUES
                (20,'2026-01-05',-3001,10,'a','RUB',-3001),
                (21,'2026-01-05',3001,10,'b','RUB',3001),
                (22,'2026-01-05',-3001,11,'c','RUB',-3001),
                (23,'2026-01-09',-5000,10,'d','RUB',-5000);
        """)
    monkeypatch.setattr(fns, "conn", lambda: connect(path))


def _match(incoming: list[Receipt], *, auto_link: bool) -> fns.Report:
    with closing(fns.conn()) as db:
        report = fns.match_receipts(db, USER.id, incoming, auto_link=auto_link)
        db.commit()
        return report


@pytest.mark.usefixtures("ledger")
def test_match_uses_callers_transaction() -> None:
    """Rolling back the caller's transaction must also undo new receipts and links."""
    with closing(fns.conn()) as db:
        report = fns.match_receipts(db, USER.id, [PURCHASE], auto_link=True)
        assert report.matched == 1
        db.rollback()
    assert fns.choices(USER, 20, Response()) == []


@pytest.mark.usefixtures("ledger")
def test_duplicate_receipt_ids() -> None:
    """Deduplicate identical receipts, but reject conflicting metadata in one batch."""
    with pytest.raises(HTTPException) as conflict:
        _match([PURCHASE, replace(PURCHASE, place="Port")], auto_link=True)
    assert conflict.value.status_code == 409
    assert _match([PURCHASE, PURCHASE], auto_link=True) == fns.Report(
        new=1, matched=1, windows=[1] * 4
    )


@pytest.mark.usefixtures("ledger")
def test_match_and_link_ownership() -> None:
    """Check both signs, a three-day delay, cash and one-to-one manual replacements."""
    expected = fns.Report(4, 2, 0, 1, 0, [2, 2, 2, 3], [0, 0, 0, 0], cash_only=1)
    assert _match(BATCH, auto_link=True) == expected
    duplicate = replace(PURCHASE, key="copy")
    assert _match([duplicate], auto_link=True) == fns.Report(1, 0, 0, 0, 1)
    response = Response()
    choices = {e.receipt.key: e for e in fns.choices(USER, 20, response)}
    assert response.headers["Cache-Control"] == "no-store"
    assert set(choices) == {"abc", "cash", "copy", "extra"}
    identity = choices["abc"].transaction_uid
    assert choices["abc"] == fns.Choice(PURCHASE, 20, manual=False, transaction_uid=identity)
    assert choices["copy"].linked is None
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
    assert _match(BATCH, auto_link=False) == fns.Report(0, 0, 3, cash_only=1)
    other = fns.choices(USER, 23, Response())[0].transaction_uid
    assert (
        fns.decide(USER, 23, fns.Decision(None, "extra", link=True, transaction_uid=other)) is True
    )
    assert all(e.linked is None for e in fns.choices(USER, 20, Response()))
    assert _match([PURCHASE], auto_link=True) == fns.Report(matched=1, skipped=1)
    assert _match([duplicate], auto_link=True) == fns.Report(skipped=1)


@pytest.mark.usefixtures("ledger")
def test_stale_snapshot_and_reimport() -> None:
    """No import may overwrite concurrent decisions or changed ledger data."""
    with closing(fns.conn()) as db:
        with pytest.raises(HTTPException) as missing:
            _revision(db, 100)
        assert missing.value.status_code == 404
        rev = _revision(db, USER.id)
        with pytest.raises(HTTPException) as stale:
            _save(db, USER.id, rev + 1, {}, {"abc": fns.Entry(PURCHASE)})
        assert stale.value.status_code == 409
    assert _match(BATCH, auto_link=False).new == 4
    assert all(e.linked is None for e in fns.choices(USER, 20, Response()))
    with pytest.raises(HTTPException) as conflict:
        _match([replace(PURCHASE, seller="Restaurant")], auto_link=True)
    assert conflict.value.status_code == 409
    with closing(fns.conn()) as db, pytest.raises(HTTPException) as changed:
        _save(db, USER.id, rev, {}, {"abc": fns.Entry(PURCHASE)})
    assert changed.value.status_code == 409


@pytest.mark.usefixtures("ledger")
def test_competing_receipts_and_unmatched_amounts() -> None:
    """Two different receipt IDs cannot claim one transaction even across imports."""
    batch = [
        PURCHASE,
        replace(PURCHASE, key="other"),
        replace(PURCHASE, key="new", amount=-1000),
        replace(PURCHASE, key="missing", amount=-1100),
    ]
    assert _match(batch, auto_link=True) == fns.Report(4, 0, 0, 2, 2, [2] * 4, [2] * 4)
    assert _match([PURCHASE], auto_link=True) == fns.Report(0, 0, 0, 1, 0, [1] * 4, [1] * 4)
    assert all(e.linked is None for e in fns.choices(USER, 20, Response()))
