# Copyright (c) 2026
import datetime as dt
import pathlib
import sqlite3

import monori.server.app.db as dbmod
from monori.server.app.connectors.base import SyncRow
from monori.server.app.ingest import period_deltas


def _first_id(c: sqlite3.Connection, sql: str, params: tuple[str | int, ...] = ()) -> int:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def test_previous_day_replay_is_discounted_through_the_posting_day_window(
    tmp_path: pathlib.Path,
) -> None:
    c = dbmod.connect(str(tmp_path / "posting_window.db"))
    uid = _first_id(
        c,
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't') RETURNING id",
    )
    account = _first_id(
        c,
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'T-Bank', 'card', 'RUB', 1) RETURNING id",
        (uid,),
    )
    connection = _first_id(
        c,
        "INSERT INTO bank_connections (user_id, bank, kind, created_at, updated_at)"
        " VALUES (?, 'tbank', 'playwright', 't', 't') RETURNING id",
        (uid,),
    )
    batch = _first_id(
        c,
        "INSERT INTO import_batches (account_id, source, created_at, uid)"
        " VALUES (?, 'sync', 't', ?) RETURNING id",
        (account, uid),
    )
    stamp = str(int(dt.datetime(2024, 2, 29, 20, 59, 59, tzinfo=dt.UTC).timestamp() * 1000))
    c.execute(
        "INSERT INTO transactions (date, amount, currency, base_amount, description, account_id,"
        " source, bank_operation, batch_id, hash) VALUES ('2024-03-01T00:00:00', -100, 'RUB',"
        " -100, 'Shop', ?, 'sync', ?, ?, 'window')",
        (account, f"tbank:detail:123:{stamp}", batch),
    )
    c.commit()

    replay = SyncRow("2024-02-29T23:59:59", -100, "Shop", "", "", "", bank_operation="")
    delta = period_deltas(c, {account: [replay]}, uid=uid, cid=connection, source_id=account)
    assert delta[account].rows == []
    assert delta[account].skipped == 1
    c.close()
