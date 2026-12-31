# Copyright (c) 2026
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from unittest.mock import MagicMock, Mock, call

import pytest

from monori.server.app import load_trace
from monori.server.app.auth import AuthenticatedUser
from monori.server.app.db_records import RowTypeError
from monori.server.app.deps import LEGACY_TRANSACTION_SELECT
from monori.server.app.routers.transaction_pages import _next_window, _read_page, _Window
from monori.server.app.routers.transactions_models import TransactionListFilters
from monori.server.app.sqlite_schema import schema_sql

USER = AuthenticatedUser(
    1, "reader@example.com", "2026-01-01", is_admin=False, last_login=None, default_account_id=None
)


@pytest.fixture
def ledger() -> Iterator[sqlite3.Connection]:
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
                       (5,'2026-01-01',-500,'Shop',11,0,'e');
        """)
        yield c


def test_read_page_counts_and_hydrates_the_same_filtered_window(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = MagicMock()
    monkeypatch.setattr(load_trace, "stage", stage)
    c = Mock(spec=sqlite3.Connection, wraps=ledger)
    filters = TransactionListFilters(limit=1, offset=1, account_id=10, q="SHOP")
    page = _read_page(c, USER, filters)
    assert page.total == 3
    assert [(row.id, row.amount) for row in page.rows] == [(2, -200)]
    assert stage.call_args_list == [
        call("db.transactions.count"),
        call("db.transactions.page"),
        call("transactions.hydrate"),
    ]
    count, data = c.execute.call_args_list
    count_sql, params = count.args
    page_sql, bindings = data.args
    assert params == bindings
    assert params["q"] == "%shop%"
    assert params["uncat"] == params["hidden"] == 0
    assert count_sql.startswith("SELECT COUNT(*)")
    assert page_sql.startswith(
        LEGACY_TRANSACTION_SELECT + " FROM transactions t WHERE id IN (SELECT id"
    )
    assert count_sql.removeprefix("SELECT COUNT(*)") in page_sql
    order = " ORDER BY date DESC, id DESC"
    assert page_sql.endswith(order + " LIMIT :limit OFFSET :offset)" + order)

    hidden = _read_page(c, USER, TransactionListFilters(hidden=True, uncategorized=True))
    assert hidden.total == 1
    assert [row.id for row in hidden.rows] == [4]
    query, params = c.execute.call_args.args
    assert query.startswith(LEGACY_TRANSACTION_SELECT)
    assert "WHERE id IN (SELECT id" not in query
    assert params["uncat"] == params["hidden"] == 1


def test_next_window_seeks_below_tied_date_without_recounting(
    ledger: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = MagicMock()
    monkeypatch.setattr(load_trace, "stage", stage)
    c = Mock(spec=sqlite3.Connection, wraps=ledger)
    previous = _Window('W/"first"', 3, "2026-01-02", 3)
    page = _next_window(c, USER.id, 2, previous)
    assert page.total == 3
    assert [row.id for row in page.rows] == [2, 1]
    c.execute.assert_called_once()
    sql, bindings = c.execute.call_args.args
    assert bindings == (previous.date, previous.last_id, USER.id, 2)
    assert sql.startswith(LEGACY_TRANSACTION_SELECT)
    assert sql.removeprefix(LEGACY_TRANSACTION_SELECT) == (
        " FROM transactions t INDEXED BY idx_tx_date"
        " WHERE (date,id) < (?,?) AND hidden=0"
        " AND account_id IN (SELECT id FROM accounts WHERE user_id=?)"
        " ORDER BY date DESC,id DESC LIMIT ?"
    )
    assert stage.call_args_list == [call("db.transactions.page"), call("transactions.hydrate")]


def test_read_page_rejects_missing_or_malformed_count() -> None:
    c = Mock(spec=sqlite3.Connection)
    c.execute.return_value.fetchone.side_effect = [None, (1.5,)]
    with pytest.raises(RuntimeError, match=r"^transaction count query returned no row$"):
        _read_page(c, USER, TransactionListFilters())
    with pytest.raises(RowTypeError, match="SQL column 'transaction count' must be an int"):
        _read_page(c, USER, TransactionListFilters())
