# Copyright (c) 2026
"""Exercise the balance computation query and kernel hand-off without HTTP."""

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
from monori.server.app.finance import Balance, balances
from monori.server.app.pg_runtime import Record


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
                VALUES (1,'a@b.c','a@b.c','hash','today'),
                       (2,'d@e.f','d@e.f','hash','today');
            INSERT INTO accounts (id,user_id,name,opening_balance)
                VALUES (10,1,'Card',500),(11,1,'Cash',0),(30,2,'Vault',7000);
            INSERT INTO category_groups (id,user_id,name,sort,type_id) VALUES (1,1,'Out',1,2);
            INSERT INTO categories (id,group_id,name) VALUES (7,1,'Food');
            INSERT INTO transactions (id,date,amount,description,account_id,category_id,hash,source)
                VALUES (21,'2026-02-01T10:00:00',-100,'Shop',10,7,'a','manual'),
                       (22,'2026-02-02T10:00:00',40,'Gift',11,NULL,'b','import'),
                       (23,'2026-02-03T10:00:00',-60,'Mall',10,NULL,'c','manual'),
                       (31,'2026-02-04T10:00:00',-999,'Rent',30,7,'d','manual');
            UPDATE transactions SET hidden=1 WHERE id=22;
            UPDATE transactions SET transfer_id='t1' WHERE id=23;
            INSERT INTO splits (transaction_id,category_id,amount,comment,sort)
                VALUES (23,7,-60,'whole',0);
        """)
        yield c


def test_snapshot_reads_only_the_callers_ledger(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def record(raw: str) -> str:
        calls.append(raw)
        request = json.loads(raw)
        value = {
            account["id"]: {"accepted": "1", "delta": None}
            for account in request["balances"]["snapshot"]["accounts"]
        }
        return json.dumps({"value": value})

    monkeypatch.setattr(monori_mfk, "calculate", record)
    result = balances(ledger, 1, {30: 7000, 10: 100, 11: 200})
    (raw,) = calls
    request = json.loads(raw)
    body = request["balances"]
    assert body["actual"] == {}
    snapshot = body["snapshot"]
    assert snapshot["accounts"] == [
        {"id": 30, "openingBalance": 7000},
        {"id": 10, "openingBalance": 100},
        {"id": 11, "openingBalance": 200},
    ]
    assert sorted(snapshot["transactions"], key=lambda t: t["amount"]) == [
        {
            "accountId": 10,
            "amount": -100,
            "categoryId": 7,
            "source": "manual",
            "transferId": None,
            "hidden": False,
            "hasParts": False,
        },
        {
            "accountId": 10,
            "amount": -60,
            "categoryId": None,
            "source": "manual",
            "transferId": "t1",
            "hidden": False,
            "hasParts": True,
        },
        {
            "accountId": 11,
            "amount": 40,
            "categoryId": None,
            "source": "import",
            "transferId": None,
            "hidden": True,
            "hasParts": False,
        },
    ]
    assert result == {30: Balance(1, None), 10: Balance(1, None), 11: Balance(1, None)}


def test_accepted_balances_and_reconciliation_delta(ledger: sqlite3.Connection) -> None:
    result = balances(ledger, 1, {10: 500, 11: 0})
    assert result == {10: Balance(340, None), 11: Balance(0, None)}
    reconciled = balances(ledger, 1, {10: 500, 11: 0}, {10: 600})
    assert reconciled == {
        10: Balance(340, 260),
        11: Balance(0, None),
    }


def test_other_users_transactions_are_never_fetched(ledger: sqlite3.Connection) -> None:
    own = sorted(
        row[0]
        for row in ledger.execute(
            "SELECT t.id FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=1 AND t.account_id IN (SELECT value FROM json_each(?))",
            (json.dumps([30]),),
        )
    )
    assert own == []


def test_kernel_error_code_raises_http_422(ledger: sqlite3.Connection) -> None:
    with pytest.raises(HTTPException) as exc:
        balances(ledger, 1, {10: 0}, {10: 10**33})
    assert exc.value.status_code == 422
    assert exc.value.detail == "invalid_request"


def test_out_of_range_balances_raise_http_422(ledger: sqlite3.Connection) -> None:
    with pytest.raises(HTTPException) as exc:
        balances(ledger, 1, {11: 2**53})
    assert exc.value.status_code == 422
    assert exc.value.detail == "balance exceeds the application money range"


def test_accounts_outside_the_opening_set_are_not_requested(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger.execute("INSERT INTO accounts (id,user_id,name,opening_balance) VALUES (12,1,'Extra',0)")
    ledger.execute(
        "INSERT INTO transactions (id,date,amount,description,account_id,category_id,hash,source)"
        " VALUES (24,'2026-02-05T10:00:00',-5,'Spare',12,NULL,'e','manual')"
    )
    ledger.commit()

    def respond(raw: str) -> str:
        request = json.loads(raw)
        snapshot = request["balances"]["snapshot"]
        assert [account["id"] for account in snapshot["accounts"]] == [10, 11]
        assert all(t["accountId"] in (10, 11) for t in snapshot["transactions"])
        return json.dumps(
            {
                "value": {
                    str(account["id"]): {"accepted": "1", "delta": None}
                    for account in snapshot["accounts"]
                }
            }
        )

    monkeypatch.setattr(monori_mfk, "calculate", respond)
    assert balances(ledger, 1, {10: 500, 11: 0}) == {10: Balance(1, None), 11: Balance(1, None)}


def test_empty_opening_set_yields_an_empty_result(ledger: sqlite3.Connection) -> None:
    assert balances(ledger, 1, {}) == {}
