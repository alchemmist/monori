# Copyright (c) 2026
"""Exercise the split and refund persistence adapters independently of HTTP."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import monori_mfk
import pytest
from alembic import command
from fastapi import HTTPException

from monori.server.app.db import _alembic_config
from monori.server.app.db_records import TransactionRecord
from monori.server.app.deps import serialize_transactions
from monori.server.app.pg_runtime import Record
from monori.server.app.routers.transactions import (
    SplitPart,
    _replace_split_rows,
    _serialized_splits,
    _validate_links,
    _validate_split_parts,
)


def _strict_row(cursor: sqlite3.Cursor, values: tuple[int | str | None, ...]) -> Record:
    """Use PostgreSQL's case-sensitive column access on the SQLite fixture."""

    class QueryRow(Record):
        __slots__ = ()
        _fields = tuple(column[0] for column in cursor.description)

    return QueryRow(values)


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "ledger.db"
    command.upgrade(_alembic_config(path), "head")
    with closing(sqlite3.connect(path)) as c:
        c.row_factory = _strict_row
        c.executescript("""
            PRAGMA foreign_keys=ON;
            INSERT INTO users (id,email,email_canonical,password_hash,created_at)
                VALUES (1,'a@b.c','a@b.c','hash','today');
            INSERT INTO accounts (id,user_id,name) VALUES (10,1,'Card'), (11,1,'Cash');
            INSERT INTO category_groups (id,user_id,name,sort,type_id) VALUES (1,1,'Out',1,2);
            INSERT INTO categories (id,group_id,name) VALUES (7,1,'Food'),(8,1,'Other');
            INSERT INTO transactions
                (id,date,amount,description,account_id,category_id,hash,currency,base_amount)
                VALUES (21,'2026-02-01T10:00:00',-100,'Shop',10,7,'a','RUB',-100),
                       (22,'2026-02-02T10:00:00',40,'Refund',11,NULL,'b','RUB',40),
                       (23,'2026-02-03T10:00:00',20,'Refund',11,NULL,'c','RUB',20);
        """)
        yield c


def test_split_identity_order_and_link_guards(ledger: sqlite3.Connection) -> None:
    c = ledger
    transaction = TransactionRecord.from_row(
        c.execute("SELECT * FROM transactions WHERE id=21").fetchone()
    )
    parts = [SplitPart(-60, 7, "fruit"), SplitPart(-40, 8, "books")]
    _validate_split_parts(c, transaction, [], 1)
    _validate_split_parts(c, transaction, parts, 1)
    with pytest.raises(HTTPException, match="unknown category"):
        _validate_split_parts(c, transaction, parts, 2)
    with pytest.raises(HTTPException, match="at least two signed parts") as invalid:
        _validate_split_parts(c, transaction, parts[:1], 1)
    assert invalid.value.status_code == 400
    _replace_split_rows(c, 21, parts)
    first, second = _serialized_splits(c, 21)
    assert first.uid
    assert second.uid
    assert first.uid != second.uid
    assert [(p.id, p.category_id, p.amount, p.comment) for p in (first, second)] == [
        (1, 7, -60, "fruit"),
        (2, 8, -40, "books"),
    ]
    assert c.execute("SELECT category_id FROM transactions WHERE id=21").fetchone()[0] is None
    retained = SplitPart(-65, 7, "apple", uid=first.uid)
    for bad in ([retained, retained], [SplitPart(-100, 8, uid="foreign")]):
        with pytest.raises(
            HTTPException, match="split parts changed; reload the transaction"
        ) as stale:
            _replace_split_rows(c, 21, bad)
        assert stale.value.status_code == 409
    c.execute(
        "INSERT INTO refund_links(refund_tx_id,original_tx_id,part_uid) VALUES(22,21,?)",
        (first.uid,),
    )
    for bad in ([], [SplitPart(-100, 8, uid=first.uid)]):
        with pytest.raises(
            HTTPException, match="unlink the refund before deleting or recategorizing its part"
        ) as linked:
            _replace_split_rows(c, 21, bad)
        assert linked.value.status_code == 409
    _replace_split_rows(c, 21, [SplitPart(-35, 8, "pen"), retained])
    new, kept = _serialized_splits(c, 21)
    assert new.uid not in (first.uid, second.uid)
    assert (kept.id, kept.uid, kept.amount, kept.comment) == (first.id, first.uid, -65, "apple")
    assert [r[0] for r in c.execute("SELECT sort FROM splits ORDER BY sort")] == [0, 1]
    _validate_links(c, 21)
    purchase, refund = serialize_transactions(
        c.cursor(), c.execute("SELECT * FROM transactions WHERE id IN (21,22) ORDER BY id")
    )
    assert [p.uid for p in purchase.splits] == [new.uid, kept.uid]
    assert refund.refund_part_id == first.uid
    _replace_split_rows(c, 21, [retained, SplitPart(-35, 8, "second", uid=new.uid)])
    assert [p.comment for p in _serialized_splits(c, 21)] == ["apple", "second"]
    c.execute("UPDATE splits SET amount=-39 WHERE uid=?", (first.uid,))
    with pytest.raises(HTTPException, match="refunds cannot exceed the original purchase"):
        _validate_links(c, 21)
    c.execute("UPDATE splits SET transaction_id=23 WHERE uid=?", (first.uid,))
    with pytest.raises(HTTPException, match="linked split part no longer exists") as missing:
        _validate_links(c, 21)
    assert missing.value.status_code == 409


def test_whole_purchase_request_and_partial_pages(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = ledger
    c.execute("INSERT INTO refund_links(refund_tx_id,original_tx_id) VALUES(23,21),(22,21)")
    c.execute("UPDATE transactions SET hidden=1 WHERE id=23")
    (purchase,) = serialize_transactions(
        c.cursor(), c.execute("SELECT * FROM transactions WHERE id=21")
    )
    assert purchase.refund_ids == [22, 23]
    assert purchase.refund_amounts == {22: 40, 23: 20}
    (refund,) = serialize_transactions(
        c.cursor(), c.execute("SELECT * FROM transactions WHERE id=22")
    )
    assert refund.refund_of_id == 21
    assert refund.refund_part_id is None
    transaction = TransactionRecord.from_row(
        c.execute("SELECT * FROM transactions WHERE id=21").fetchone()
    )
    with pytest.raises(HTTPException, match="refund transactions cannot be split") as conflict:
        _validate_split_parts(c, transaction, [SplitPart(-50, 7), SplitPart(-50, 8)], 1)
    assert conflict.value.status_code == 400
    calls: list[str] = []
    native = monori_mfk.calculate

    def record(raw: str) -> str:
        calls.append(raw)
        return native(raw)

    monkeypatch.setattr(monori_mfk, "calculate", record)
    _validate_links(c, 21)
    (raw,) = calls
    request = json.loads(raw)
    assert request["category"] == "whole"
    assert request["purchase"] == {
        "id": "21",
        "account": "10",
        "amount": "-100",
        "currency": "RUB",
        "date": "2026-02-01",
    }
    assert sorted(request["refunds"], key=lambda r: r["id"]) == [
        {"id": "22", "account": "11", "amount": "40", "currency": "RUB", "date": "2026-02-02"},
        {"id": "23", "account": "11", "amount": "20", "currency": "RUB", "date": "2026-02-03"},
    ]
    c.execute("UPDATE accounts SET currency='USD' WHERE id=11")
    _validate_links(c, 21)
    c.execute("UPDATE transactions SET currency='USD' WHERE id=22")
    with pytest.raises(HTTPException, match="refund currency must match") as mismatch:
        _validate_links(c, 21)
    assert mismatch.value.status_code == 400
    c.execute("UPDATE transactions SET currency='RUB' WHERE id=22")
    c.execute("UPDATE accounts SET currency='RUB' WHERE id=11")
    c.execute("UPDATE transactions SET date='2026-02-01T10:00:00' WHERE id=22")
    _validate_links(c, 21)
    c.execute("UPDATE transactions SET date='2026-02-01T09:59:59' WHERE id=22")
    with pytest.raises(
        HTTPException, match="a refund cannot predate its original purchase"
    ) as early:
        _validate_links(c, 21)
    assert early.value.status_code == 400
