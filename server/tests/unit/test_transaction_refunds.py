# Copyright (c) 2026
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from monori.server.app.db_records import RowTypeError, TransactionRecord
from monori.server.app.importer import tx_hash
from monori.server.app.routers.transaction_refunds import _extract_credit
from monori.server.app.routers.transactions_models import RefundBody
from monori.server.app.sqlite_schema import schema_sql


@pytest.fixture
def credit() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript(schema_sql())
        db.executescript(
            """
            PRAGMA foreign_keys=ON;
            INSERT INTO accounts (id,name) VALUES (10,'Card');
            INSERT INTO category_groups (id,name,sort,type_id) VALUES (1,'Income',1,1);
            INSERT INTO categories (id,group_id,name) VALUES (2,1,'Salary');
            INSERT INTO transactions (id,account_id,date,amount,description,comment,currency,card,
                hidden,hash,import_account_id,import_hash,base_amount)
            VALUES (5,10,'2026-03-01',1000,'Shop','bank','USD','*1234',1,'current',10,'old',90000);
            INSERT INTO splits (transaction_id,category_id,amount,sort,comment)
            VALUES (5,2,400,0,'refund'),(5,2,600,1,'kept');
            """
        )
        yield db


def _credit(db: sqlite3.Connection) -> TransactionRecord:
    return TransactionRecord.from_row(
        db.execute("SELECT * FROM transactions WHERE id=5").fetchone()
    )


def _part(db: sqlite3.Connection, amount: int = 400) -> RefundBody:
    uid = db.execute("SELECT uid FROM splits WHERE sort=0").fetchone()[0]
    return RefundBody(originalId=1, sourceUid=uid, sourceAmount=amount)


def test_extract_credit_preserves_import_facts_and_rolls_back_with_link(
    credit: sqlite3.Connection,
) -> None:
    before = credit.execute("SELECT * FROM transactions").fetchall()
    parts = credit.execute("SELECT * FROM splits ORDER BY sort").fetchall()
    child = _extract_credit(credit, _credit(credit), _part(credit))
    assert not credit.execute("SELECT 1 FROM splits").fetchall()
    parent = credit.execute(
        "SELECT amount,category_id,comment,hash,import_account_id,import_hash,base_amount"
        " FROM transactions WHERE id=5"
    ).fetchone()
    assert tuple(parent) == (600, 2, "bank\nkept", "current", 10, "old", None)
    row = credit.execute(
        "SELECT account_id,amount,currency,card,hidden,comment,source,hash,"
        " import_account_id,import_hash,base_amount,actual_account_amount"
        " FROM transactions WHERE id=?",
        (child,),
    ).fetchone()
    assert tuple(row) == (
        10,
        400,
        "USD",
        "*1234",
        1,
        "refund",
        "manual",
        tx_hash(10, "2026-03-01", 400, "Shop"),
        None,
        None,
        None,
        None,
    )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), credit:
        credit.execute(
            "INSERT INTO refund_links (refund_tx_id,original_tx_id) VALUES (?,1)", (child,)
        )
    assert credit.execute("SELECT * FROM transactions").fetchall() == before
    assert credit.execute("SELECT * FROM splits ORDER BY sort").fetchall() == parts


def test_missing_refund_id_identifies_the_failed_write_and_rolls_back(
    credit: sqlite3.Connection,
) -> None:
    def execute(sql: str, params: tuple[int | str, ...]) -> sqlite3.Cursor:
        cursor = credit.execute(sql, params)
        if cursor.description is not None:
            return cursor
        return Mock(spec=sqlite3.Cursor, rowcount=cursor.rowcount, lastrowid=None)

    db = Mock(spec=sqlite3.Connection)
    db.execute.side_effect = execute
    before = credit.execute("SELECT * FROM transactions").fetchall()
    parts = credit.execute("SELECT * FROM splits ORDER BY sort").fetchall()
    with pytest.raises(RowTypeError, match="'refund_tx_id'"), credit:
        _extract_credit(db, _credit(credit), _part(credit))
    assert credit.execute("SELECT * FROM transactions").fetchall() == before
    assert credit.execute("SELECT * FROM splits ORDER BY sort").fetchall() == parts


def test_whole_credit_needs_no_extraction_or_shadow_change(credit: sqlite3.Connection) -> None:
    credit.execute("DELETE FROM splits")
    tx = _credit(credit)
    changes = credit.total_changes
    assert _extract_credit(credit, tx, RefundBody(originalId=1)) == tx.id
    with pytest.raises(HTTPException) as error:
        _extract_credit(credit, tx, RefundBody(originalId=1, sourceAmount=400))
    assert error.value.status_code == 400
    assert error.value.detail == "select a refund part"
    assert credit.total_changes == changes


@pytest.mark.parametrize(
    ("total", "requested", "detail"),
    [
        (1000, 399, "refund amount changed; reload the transaction"),
        (400, 400, "refund amount changed; reload the transaction"),
        (1001, 400, "split changed; reload the transaction"),
    ],
)
def test_stale_credit_keeps_allocations_and_shadow(
    credit: sqlite3.Connection, total: int, requested: int, detail: str
) -> None:
    credit.execute("UPDATE transactions SET amount=? WHERE id=5", (total,))
    credit.commit()
    parts = credit.execute("SELECT * FROM splits ORDER BY sort").fetchall()
    with pytest.raises(HTTPException) as error, credit:
        _extract_credit(credit, _credit(credit), _part(credit, requested))
    assert error.value.status_code == 409
    assert error.value.detail == detail
    assert credit.execute("SELECT * FROM splits ORDER BY sort").fetchall() == parts
    assert credit.execute("SELECT base_amount FROM transactions").fetchone()[0] == 90000
