# Copyright (c) 2026
import datetime
import pathlib

import monori.server.app.db as dbmod
from monori.server.app.connectors.bank_links import tbank_operation_stamp
from monori.server.app.connectors.base import SyncRow
from monori.server.app.ingest import period_deltas


def _first_id(c, sql: str, params: tuple = ()) -> int:
    row = c.execute(sql, params).fetchone()
    assert row is not None
    return int(row[0])


def test_midnight_detail_reference_without_receipt_refines_the_stored_stamp(
    tmp_path: pathlib.Path,
) -> None:
    c = dbmod.connect(str(tmp_path / "linked.db"))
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
    # a batch with no sync receipt leaves the stored row without an origin,
    # so only the midnight-refined stamp can reserve it
    batch = _first_id(
        c,
        "INSERT INTO import_batches (account_id, source, created_at, uid)"
        " VALUES (?, 'sync', 't', ?) RETURNING id",
        (account, uid),
    )
    epoch_ms = str(
        int(datetime.datetime(2026, 1, 4, 21, 30, tzinfo=datetime.UTC).timestamp() * 1000)
    )
    stored_ref = f"tbank:detail:9:{epoch_ms}"
    c.execute(
        "INSERT INTO transactions (date, amount, description, account_id, source, bank_operation,"
        " batch_id, hash) VALUES ('2026-01-05T00:00:00', -100, 'Lenta', ?, 'sync', ?,"
        " ?, 'seedd')",
        (account, stored_ref, batch),
    )
    c.commit()

    replay = SyncRow("2026-01-05T00:00:00", -100, "Lenta", "", "", "", bank_operation=stored_ref)
    delta = period_deltas(c, {account: [replay]}, uid=uid, cid=connection, source_id=account)
    assert delta[account].rows == []
    assert delta[account].skipped == 1

    # a replay with a different fingerprint is a fresh operation
    other_ref = "tbank:detail:9:" + str(
        int(datetime.datetime(2020, 2, 2, 10, 0, tzinfo=datetime.UTC).timestamp() * 1000)
    )
    fresh = SyncRow(
        "2026-01-05T00:00:00", -300, "Okey", "", "", "", bank_operation=other_ref
    )
    delta = period_deltas(c, {account: [fresh]}, uid=uid, cid=connection, source_id=account)
    assert delta[account].rows == [fresh]
    assert delta[account].skipped == 0

    # detail references far outside the midnight window keep the sheet stamp
    far_epoch_ms = str(
        int(datetime.datetime(2026, 1, 1, 12, 0, tzinfo=datetime.UTC).timestamp() * 1000)
    )
    far_ref = f"tbank:detail:9:{far_epoch_ms}"
    assert tbank_operation_stamp("2026-01-05T00:00:00", far_ref) == "2026-01-05T00:00:00"
    c.close()
