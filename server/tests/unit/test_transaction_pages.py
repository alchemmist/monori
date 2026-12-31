# Copyright (c) 2026
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import fields
from unittest.mock import MagicMock, Mock, call

import monori_mfk
import pytest
from fastapi import Request, Response

from monori.server.app import load_trace, transaction_queries
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db_records import RowTypeError, TransactionRecord
from monori.server.app.deps import serialize_transactions
from monori.server.app.ledger_models import TransactionResponse
from monori.server.app.pg_runtime import Connection as PostgresConnection
from monori.server.app.routers import transaction_pages
from monori.server.app.routers.transaction_pages import _next_window, _Window
from monori.server.app.routers.transactions_models import TransactionListFilters
from monori.server.app.sqlite_schema import schema_sql
from monori.server.app.transaction_queries import read_page

USER = AuthenticatedUser(
    1, "reader@example.com", "2026-01-01", is_admin=False, last_login=None, default_account_id=None
)


def _serialize_legacy_rows(cur: sqlite3.Cursor, rows: sqlite3.Cursor) -> list[TransactionResponse]:
    columns = sorted(column[0] for column in rows.description)
    assert columns == sorted(field.name for field in fields(TransactionRecord))
    return serialize_transactions(cur, rows)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setattr(transaction_pages, "serialize_transactions", _serialize_legacy_rows)
    monkeypatch.setattr(transaction_queries, "serialize_transactions", _serialize_legacy_rows)
    with closing(sqlite3.connect(":memory:")) as c:
        c.row_factory = sqlite3.Row
        c.executescript(schema_sql())
        c.executescript("""
            INSERT INTO users (id,email,email_canonical,password_hash,created_at)
                VALUES (1,'a@b.c','a@b.c','hash','today'), (2,'x@y.z','x@y.z','hash','today');
            INSERT INTO accounts (id,user_id,name) VALUES (10,1,'Card'), (11,2,'Other');
            INSERT INTO transactions (id,date,amount,description,account_id,hidden,hash)
                VALUES (1,'2026-01-01',-100,'Shop',10,0,'a'),
                       (2,'2026-01-02',-200,'Shop',10,0,'b'),
                       (3,'2026-01-02',-300,'Shop',10,0,'c'),
                       (4,'2026-01-01',-400,'Shop',10,1,'d'),
                       (5,'2026-01-01',-500,'Shop',11,0,'e'),
                       (6,'2026-01-03',-600,'Shop',10,0,'f'),
                       (7,'2026-01-03',-700,'Shop',10,0,'g'),
                       (8,'2026-01-04',-800,'Market',10,0,'h');
        """)
        yield c


def test_read_page_counts_and_hydrates_the_same_filtered_window(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = MagicMock()
    monkeypatch.setattr(load_trace, "stage", stage)
    c = Mock(spec=sqlite3.Connection, wraps=ledger)
    filters = TransactionListFilters(limit=2, offset=2, account_id=10, q="SHOP")
    page = read_page(c, USER, filters)
    assert page.total == 5
    assert [(row.id, row.amount) for row in page.rows] == [(3, -300), (2, -200)]
    assert stage.call_args_list == [
        call("db.transactions.count"),
        call("db.transactions.page"),
        call("transactions.hydrate"),
    ]
    count, data = c.execute.call_args_list
    _, params = count.args
    page_sql, bindings = data.args
    assert params == bindings
    assert params["uid"] == USER.id
    assert params["acct"] == 10
    assert params["q"] == "%shop%"
    assert params["uncat"] == params["hidden"] == 0
    assert params["limit"] == params["offset"] == 2
    id_window = re.compile(
        r"\bIN\s*\(\s*SELECT\s+(?:t\s*\.\s*)?id\s+FROM\s+transactions\b", re.IGNORECASE
    )
    assert id_window.search(page_sql)

    hidden = read_page(c, USER, TransactionListFilters(hidden=True, uncategorized=True))
    assert hidden.total == 1
    assert [row.id for row in hidden.rows] == [4]
    query, params = c.execute.call_args.args
    assert not id_window.search(query)
    assert params["uncat"] == params["hidden"] == 1


@pytest.mark.parametrize("connection_type", [sqlite3.Connection, PostgresConnection])
def test_next_window_seeks_below_tied_date_without_recounting(
    ledger: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    connection_type: type[sqlite3.Connection | PostgresConnection],
) -> None:
    stage = MagicMock()
    monkeypatch.setattr(load_trace, "stage", stage)
    c = Mock(spec=connection_type, wraps=ledger)
    previous = _Window('W/"first"', 6, "2026-01-02", 3)
    page = _next_window(c, USER.id, 2, previous)
    assert page.total == 6
    assert [row.id for row in page.rows] == [2, 1]
    c.execute.assert_called_once()
    sql, bindings = c.execute.call_args.args
    assert bindings == (previous.date, previous.last_id, USER.id, 2)
    index_hint = re.search(r"\bINDEXED\s+BY\s+idx_tx_date\b", sql, re.IGNORECASE)
    assert bool(index_hint) == (connection_type is sqlite3.Connection)
    assert stage.call_args_list == [call("db.transactions.page"), call("transactions.hydrate")]


def test_read_page_rejects_missing_or_malformed_count() -> None:
    c = Mock(spec=sqlite3.Connection)
    c.execute.return_value.fetchone.side_effect = [None, (1.5,)]
    with pytest.raises(RuntimeError, match=r"^transaction count query returned no row$"):
        read_page(c, USER, TransactionListFilters())
    with pytest.raises(RowTypeError, match="SQL column 'transaction count' must be an int"):
        read_page(c, USER, TransactionListFilters())


def test_binary_page_cache(ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transaction_pages, "conn", lambda: ledger)
    tags: dict[tuple[int, str, int, int], _Window] = {}
    monkeypatch.setattr(transaction_pages, "_PAGE_TAGS", tags)
    monkeypatch.setattr(transaction_pages, "_BASES", {})
    filters = TransactionListFilters(limit=2, offset=1)
    page = read_page(ledger, USER, filters)
    headers = [(b"accept", transaction_pages.LEDGER_MEDIA.encode())]
    request = Request({"type": "http", "headers": headers, "query_string": b"limit=2&offset=1"})
    result = transaction_pages.list_transactions(request, Response(), USER, filters)
    assert isinstance(result, Response)
    assert result.body == monori_mfk.ledger_page(page.total, page.rows)
    key = USER.id, result.headers["X-Monori-Ledger"], filters.limit, filters.offset
    assert tags == {key: _Window(result.headers["etag"], 6, "2026-01-03", 6)}
