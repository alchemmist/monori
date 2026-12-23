# Copyright (c) 2026
import json
import sqlite3
from unittest.mock import Mock, call

import pytest
from fastapi import HTTPException

from monori.server.app.deps import begin_ledger_read, serialize_transactions
from monori.server.app.pg_runtime import Connection


def test_serialize_transactions_uses_one_split_lookup_for_the_entire_page() -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY, date TEXT, amount INTEGER, description TEXT,
            bank_category TEXT, mcc TEXT, category_id INTEGER, account_id INTEGER,
            transfer_id TEXT, comment TEXT, source TEXT, hidden INTEGER
        );
        CREATE TABLE accounts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL);
        CREATE TABLE splits (
            id INTEGER PRIMARY KEY, transaction_id INTEGER, category_id INTEGER,
            amount INTEGER, comment TEXT, uid TEXT DEFAULT 'test', sort INTEGER DEFAULT 0
        );
        CREATE TABLE refund_links (
            refund_tx_id INTEGER PRIMARY KEY, original_tx_id INTEGER NOT NULL, part_uid TEXT
        );
        CREATE INDEX idx_refund_links_original ON refund_links (original_tx_id);
        INSERT INTO accounts VALUES (1, 1), (2, 2);
        """,
    )
    connection.executemany(
        "INSERT INTO transactions VALUES (?, '2026-01-01', -1, 'row', '', '',"
        " NULL, 1, NULL, '', 'sync', 0)",
        ((tx_id,) for tx_id in range(1, 1002)),
    )
    connection.execute(
        "INSERT INTO transactions VALUES (1002, '2026-01-01', 1, 'other user', '', '',"
        " NULL, 2, NULL, '', 'sync', 0)",
    )
    connection.executemany(
        "INSERT INTO refund_links (refund_tx_id, original_tx_id) VALUES (?, ?)",
        ((1001, 1), (1002, 1)),
    )
    connection.executemany(
        "INSERT INTO splits (id, transaction_id, category_id, amount, comment)"
        " VALUES (?, ?, 7, -1, 'part')",
        ((1, 1), (2, 1001)),
    )
    statements: list[str] = []
    connection.set_trace_callback(statements.append)
    cursor = connection.cursor()
    rows = cursor.execute("SELECT * FROM transactions WHERE account_id=1 ORDER BY id").fetchall()

    result = serialize_transactions(cursor, rows)

    split_queries = [statement for statement in statements if "FROM splits" in statement]
    assert len(split_queries) == 1
    assert json.dumps(list(range(1, 1002))) in split_queries[0]
    assert result[0].splits[0].category_id == 7
    assert result[0].refund_ids == [1001]
    assert result[0].refund_amounts == {1001: -1}
    assert result[-1].refund_amounts == {}
    assert result[-1].splits[0].comment == "part"
    assert result[-1].refund_of_id == 1
    refund_queries = [statement for statement in statements if "matching AS" in statement]
    assert len(refund_queries) == 1


def test_ledger_read_rejects_a_deleted_owner() -> None:
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, ledger_revision INTEGER)")
        with pytest.raises(HTTPException) as error:
            begin_ledger_read(db, 1)
        assert error.value.status_code == 401
    finally:
        db.close()


def test_ledger_revision_is_the_first_read_after_isolation() -> None:
    db = Mock(spec=Connection)
    db.execute.return_value.fetchone.return_value = (2**53 + 1,)
    assert begin_ledger_read(db, 3) == "9007199254740993"
    assert db.execute.call_args_list == [
        call("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"),
        call("SELECT ledger_revision FROM users WHERE id=?", (3,)),
    ]
