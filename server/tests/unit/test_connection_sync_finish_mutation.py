# Copyright (c) 2026
"""
Mutation-focused coverage for the sync tail of a bank connection.

``_finish_account`` is where a pull becomes ledger rows: the user's rules are
loaded, rows the ledger already holds are dropped, the rest are split across the
accounts that own the card they were bought on, and every slice is committed as
its own import batch.  Before this module it was only reached through HTTP
routes with one account and a trivial feed, so nothing pinned the order the
batches are written in, the batch id threaded into each transaction, the
redelivery counter that belongs to the synced account alone, or the session
cached for the next pull.

``_account_since`` decides whether a linked account may reuse the connection's
cursor, and ``_sync_accounts`` is the loop that walks the linked accounts, parks
a login that asks for an SMS code, and carries the session from one pull to the
next.  Card-tail routing is asserted against the real binding column as well, so
a binding read that stops splitting the comma-separated list stops routing
instead of passing unnoticed.

A failure that reaches the API is recorded through ``_fail``, which is the only
place the connector's own message survives: the log line has to name the
connection and the error while the response keeps the sanitized sentence.
"""

from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
import monori.server.app.routers.connections as conns
from monori.server.app import ingest
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    Connector,
    ConnectorChallenge,
    ConnectorParam,
    PublicConnectorError,
    SmsRequiredError,
    SyncResult,
    SyncRow,
)
from monori.server.app.domain_types import ConnectionStatus, TransactionSource
from monori.server.app.routers.connections import (
    ConnectionRow,
    LinkedAccount,
    SyncContext,
    _account_since,
    _fail,
    _finish_account,
    _route_rows,
    _sync_accounts,
)
from monori.server.app.rules import Engine, Facts
from monori.server.app.sync_runner import SyncRequest
from monori.server.app.transfer_service import MergedTransfer, TransferCandidate

KEYRING = ("tbank", "playwright")
AWAITING_SMS = "awaiting_sms"

type Cell = int | float | str | bytes | None
type SyncOutcome = SyncResult | BaseException | tuple[list[SyncRow], dict[str, Cell] | None]


def _connection_row(**overrides: Cell) -> ConnectionRow:
    """
    Build the persisted row for connection 1, overriding the named fields.

    The fixture database holds exactly one connection, so every test here works
    against its real id rather than a stand-in number.
    """
    fields: dict[str, Cell] = {
        "credentials_encrypted": None,
        "session_encrypted": None,
        "last_sync": None,
        "pending_account_id": None,
        "last_error": None,
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    fields.update(overrides)
    return ConnectionRow(
        id=1,
        bank="tbank",
        kind="playwright",
        status=ConnectionStatus.DISCONNECTED,
        **fields,
    )


def _db(tmp_path: Path) -> dbmod.DatabaseConnection:
    """
    Open a schema-current database holding one user, account and connection.
    """
    c = dbmod.connect(str(tmp_path / "connections.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    c.execute(
        "INSERT INTO bank_connections (id, user_id, bank, kind, created_at, updated_at)"
        " VALUES (1, 1, 'tbank', 'playwright', 't', 't')",
    )
    c.execute(
        "INSERT INTO accounts (id, user_id, name, sort, connection_id) VALUES (2, 1, 'main', 1, 1)",
    )
    c.commit()
    return c


def _link_account(
    c: dbmod.DatabaseConnection,
    account_id: int,
    name: str,
    sort: int,
    card_tails: str = "",
) -> None:
    """
    Attach another account to connection 1, optionally binding card tails.

    ``card_tails`` is what the sync router matches a pulled card against.
    """
    c.execute(
        "INSERT INTO accounts (id, user_id, name, sort, connection_id, card_tails, bank_ref)"
        " VALUES (?, 1, ?, ?, 1, ?, ?)",
        (account_id, name, sort, card_tails, ""),
    )
    c.commit()


def _bind_tails(c: dbmod.DatabaseConnection, account_id: int, tails: str) -> None:
    """
    Bind a comma-separated list of card tails to an account.
    """
    c.execute("UPDATE accounts SET card_tails=? WHERE id=?", (tails, account_id))
    c.commit()


def _feed(*specs: tuple[str, int, str]) -> list[SyncRow]:
    """
    Build a sync feed from ``(card, amount, description)`` triples.

    Each triple lands on its own day, so two rows never share the
    ``(day, amount, description)`` identity the ledger de-duplicates on.
    """
    return [
        SyncRow(
            date=f"2026-01-{index + 1:02d}",
            amount=amount,
            description=description,
            bank_category="",
            mcc="",
            card=card,
        )
        for index, (card, amount, description) in enumerate(specs)
    ]


def _row_on(card: str, date: str, amount: int, description: str) -> SyncRow:
    """
    Build one synced operation on a given card, day and amount.
    """
    return SyncRow(
        date=date,
        amount=amount,
        description=description,
        bank_category="",
        mcc="",
        card=card,
    )


def _sync_row(card: str) -> SyncRow:
    """
    Build one synced operation on the given card.
    """
    return SyncRow(
        date="2026-01-01",
        amount=-100,
        description="purchase",
        bank_category="",
        mcc="",
        card=card,
    )


def _batch_rows(c: dbmod.DatabaseConnection) -> list[tuple[int, int, int, int]]:
    """
    Return every import batch as ``(account_id, inserted, skipped, id)``.
    """
    return [
        (int(row[0]), int(row[1]), int(row[2]), int(row[3]))
        for row in c.execute(
            "SELECT account_id, inserted, skipped, id FROM import_batches ORDER BY id"
        )
    ]


def test_finish_account_writes_the_synced_account_batch_first(
    tmp_path: Path,
) -> None:
    """
    Hand the lowest batch id to the account the pull was asked for.

    The stable sort keys the synced account to the front of the loop, so its
    batch is inserted first; without the key, or with an inverted or broken
    one, a routed account takes that slot instead and the summaries come back
    in the wrong order.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    _link_account(c, 3, "second", 2, "8888")
    result = SyncResult(rows=_feed(("4321", -100, "alpha"), ("8888", -200, "beta")))
    summaries, unmapped = _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, result)
    assert unmapped == {}
    assert [summary.account_id for summary in summaries] == [2, 3]
    assert [row[0] for row in _batch_rows(c)] == [2, 3]
    first, second = summaries
    assert first.batch_id is not None
    assert second.batch_id is not None
    assert first.batch_id < second.batch_id
    c.close()


def test_finish_account_writes_the_synced_batch_first_even_when_it_is_last(
    tmp_path: Path,
) -> None:
    """
    Keep the synced account first in the batch sequence despite its id.

    Here the pull was asked for the *newer* account, so iterating the routing
    map in insertion order would give the older account the first batch id and
    return the summaries in the wrong order.  A dropped, inverted or broken sort
    key all show up as the synced account ending up second.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "older", 2, "8888")
    _bind_tails(c, 2, "4321")
    result = SyncResult(rows=_feed(("8888", -100, "alpha"), ("4321", -200, "beta")))
    summaries, unmapped = _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 3, result)
    assert unmapped == {}
    assert [summary.account_id for summary in summaries] == [3, 2]
    assert [row[0] for row in _batch_rows(c)] == [3, 2]
    synced, routed = summaries
    assert synced.batch_id is not None
    assert routed.batch_id is not None
    assert synced.batch_id < routed.batch_id
    assert (synced.inserted, routed.inserted) == (1, 1)
    c.close()


def test_finish_account_stamps_each_transaction_with_its_own_batch(
    tmp_path: Path,
) -> None:
    """
    Thread the freshly inserted batch id into the rows it carried.

    A dropped or hardcoded id leaves the transactions pointing at another
    account's batch, or at no batch at all, and the per-account summary stops
    describing anything that can be found again.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    _link_account(c, 3, "second", 2, "8888")
    result = SyncResult(rows=_feed(("4321", -100, "alpha"), ("8888", -200, "beta")))
    summaries, _unmapped = _finish_account(
        SyncContext(c, _connection_row(), {}, None, 1), 2, result
    )
    synced, routed = summaries
    assert (synced.inserted, synced.skipped) == (1, 0)
    assert (routed.inserted, routed.skipped) == (1, 0)
    stamped = [
        (int(row[0]), row[1])
        for row in c.execute(
            "SELECT account_id, batch_id FROM transactions ORDER BY account_id, id"
        )
    ]
    assert stamped == [(2, synced.batch_id), (3, routed.batch_id)]
    c.close()


def test_finish_account_writes_the_empty_synced_slice_first(
    tmp_path: Path,
) -> None:
    """
    Still open the synced account's batch when the feed routed away entirely.

    An empty slice for the account that was pulled is not a slice to skip: a key
    that ranks on the routed rows instead of the account id sorts "non-empty
    first" and hands the first batch id to the account that actually received
    the rows.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2, "8888")
    result = SyncResult(rows=_feed(("8888", -100, "alpha")))
    summaries, unmapped = _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, result)
    assert unmapped == {}
    assert [summary.account_id for summary in summaries] == [2, 3]
    assert _batch_rows(c) == [(2, 0, 0, 1), (3, 1, 0, 2)]
    c.close()


def test_finish_account_counts_redelivered_rows_on_the_synced_account(
    tmp_path: Path,
) -> None:
    """
    Charge rows the ledger already holds to the account that was pulled.

    The workbook row below is the same bank operation seen from another door,
    so the pull drops it; it still belongs to the synced account's batch and
    summary.  Assigning or subtracting the counter instead of adding it reports
    the drop somewhere else, or as a negative number of skips.
    """
    c = _db(tmp_path)
    c.execute(
        "INSERT INTO transactions"
        " (date, amount, currency, base_amount, description, account_id, source, hash)"
        " VALUES ('2026-01-01', -500, 'RUB', -500, 'coffee', 2, 'workbook', 'seed-hash')"
    )
    c.commit()
    result = SyncResult(rows=_feed(("4321", -500, "coffee"), ("4321", -700, "groceries")))
    summaries, _unmapped = _finish_account(
        SyncContext(c, _connection_row(), {}, None, 1), 2, result
    )
    assert [summary.account_id for summary in summaries] == [2]
    summary = summaries[0]
    assert (summary.inserted, summary.skipped) == (1, 1)
    assert _batch_rows(c) == [(2, 1, 1, 1)]
    c.close()


def test_finish_account_adds_the_dropped_rows_to_the_batch_it_counted_them(
    tmp_path: Path,
) -> None:
    """Each of the two stored purchases discounts one occurrence, never two."""
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    ledger = (
        "INSERT INTO transactions"
        " (date, amount, currency, base_amount, description, account_id, source, hash)"
        " VALUES (?, ?, 'RUB', ?, ?, ?, 'workbook', ?)"
    )
    for date, amount, text in (
        ("2026-01-01", -100, "alpha"),
        ("2026-01-06", -400, "echo"),
    ):
        c.execute(ledger, (date, amount, amount, text, 2, ingest.tx_hash(2, date, amount, text)))
    c.commit()
    result = SyncResult(
        rows=[
            _row_on("4321", "2026-01-01", -100, "alpha"),
            _row_on("4321", "2026-01-01", -100, "alpha"),
            _row_on("5150", "2026-01-05", -500, "delta"),
            _row_on("4444", "2026-01-06", -400, "echo"),
            _row_on("4444", "2026-01-06", -400, "ECHO"),
        ]
    )
    summaries, unmapped = _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, result)
    assert unmapped == {"5150": 1, "4444": 1}
    assert [summary.account_id for summary in summaries] == [2]
    assert [summary.inserted for summary in summaries] == [3]
    assert [summary.skipped for summary in summaries] == [2]
    assert _batch_rows(c) == [(2, 3, 2, 1)]
    c.close()


def test_finish_account_reserves_foreign_imports_before_currency_specific_fuzzy_matches(
    tmp_path: Path,
) -> None:
    c = _db(tmp_path)
    c.execute("UPDATE accounts SET currency='GEL' WHERE id=2")
    c.execute(
        "INSERT INTO exchange_rates (day, code, rub_per_unit, source)"
        " VALUES ('2026-01-01', 'GEL', 30, 'manual')"
    )
    day = "2026-01-01"
    imported = [_row_on("4321", day, -100, text) for text in ("Bakery", "Milk")]
    ingest.commit_rows(c, 2, imported, TransactionSource.IMPORT)
    c.execute(
        "UPDATE transactions SET description='Bread', hash=? WHERE description='Bakery'",
        (ingest.tx_hash(2, day, -100, "Bread", "GEL"),),
    )
    feed = [_row_on("4321", day, -100, text) for text in ("Bakery", "BREAD", "Milk", "MILK")]
    feed[2].currency = " rub "
    summaries, _ = _finish_account(
        SyncContext(c, _connection_row(), {}, None, 1), 2, SyncResult(rows=feed)
    )
    assert [(s.inserted, s.skipped) for s in summaries] == [(2, 2)]
    assert [
        (row[0], row[1], row[2])
        for row in c.execute(
            "SELECT description, currency, base_amount FROM transactions WHERE source='sync'"
            " ORDER BY id"
        )
    ] == [("BREAD", "GEL", -3000), ("Milk", "RUB", -100)]
    c.close()


def test_finish_account_caches_the_session_the_pull_handed_back(
    tmp_path: Path,
) -> None:
    """
    Store the returned session against the connection that produced it.

    Without this the next pull logs in from scratch; against the wrong
    connection it would hand one login's cookie to another.
    """
    c = _db(tmp_path)
    _finish_account(
        SyncContext(c, _connection_row(), {}, None, 1),
        2,
        SyncResult(rows=[], session={"token": "cached"}),
    )
    stored = c.execute("SELECT session_encrypted FROM bank_connections WHERE id=1").fetchone()
    assert conns.crypto.decrypt(stored[0]) == {"token": "cached"}
    c.close()


def test_finish_account_leaves_a_pull_without_a_session_alone(
    tmp_path: Path,
) -> None:
    """
    Keep the previously cached session when the pull returns none at all.

    A missing attribute must not be read as "clear it".
    """
    c = _db(tmp_path)
    c.execute(
        "UPDATE bank_connections SET session_encrypted=? WHERE id=1",
        (conns.crypto.encrypt({"token": "old"}),),
    )
    c.commit()
    _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, SyncResult(rows=[]))
    stored = c.execute("SELECT session_encrypted FROM bank_connections WHERE id=1").fetchone()
    assert conns.crypto.decrypt(stored[0]) == {"token": "old"}
    c.close()


def test_finish_account_asks_the_transfer_detector_about_the_owner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Run the transfer detector for the user who owns the connection.

    Asking about nobody matches no ledger at all, so the automatic merge of
    confident transfer pairs would quietly stop happening after every sync.
    """
    c = _db(tmp_path)
    seen: list[int] = []

    def spy(
        _c: dbmod.DatabaseConnection, uid: int, *_rest: int
    ) -> tuple[list[MergedTransfer], list[TransferCandidate]]:
        seen.append(uid)
        return [], []

    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (7, 'owner@e.co', 'owner@e.co', 'h', 't')"
    )
    c.execute("UPDATE bank_connections SET user_id=7 WHERE id=1")
    c.execute("UPDATE accounts SET user_id=7 WHERE id=2")
    monkeypatch.setattr(conns, "detect", spy)
    _finish_account(SyncContext(c, _connection_row(), {}, None, 7), 2, SyncResult(rows=[]))
    assert seen == [7]
    c.close()


def test_finish_account_feeds_the_loaded_rules_to_the_categorizer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Check the sign and normalized keyword list handed to the shared engine.
    """
    seen: list[Engine] = []
    real = Engine.fallback

    def spy(engine: Engine, facts: Facts) -> int | None:
        seen.append(engine)
        return real(engine, facts)

    monkeypatch.setattr(Engine, "fallback", spy)
    c = _db(tmp_path)
    c.execute(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
        " VALUES (1, 1, 'daily', 0, 2)"
    )
    c.execute(
        "INSERT INTO categories (id, group_id, name, keywords, sort)"
        " VALUES (9, 1, 'Food', 'cafe', 0)"
    )
    c.commit()
    feed = [_row_on("4321", "2026-01-01", -100, "CAFE")]
    _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, SyncResult(rows=feed))
    assert seen[0].signs == {9: -1}
    assert seen[0].keywords == [(9, ["cafe"])]
    c.close()


def test_finish_account_applies_the_rules_under_the_names_the_query_reports(
    tmp_path: Path,
) -> None:
    """
    Carry a keyword match from the rule tables all the way into the ledger.

    The expense rule is declared once, on the category, but it only reaches a
    row after the group join has said which side of the ledger the category sits
    on.  A row whose description matches the keyword has to be stored against
    that category while a row that matches nothing stays uncategorised, so the
    feed deliberately mixes one of each.
    """
    c = _db(tmp_path)
    c.execute(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
        " VALUES (1, 1, 'daily', 0, 2)"
    )
    c.execute(
        "INSERT INTO categories (id, group_id, name, keywords, sort)"
        " VALUES (9, 1, 'Food', 'cafe', 0)"
    )
    c.commit()
    rows = [
        _row_on("4321", "2026-01-01", -100, "CAFE MORNING"),
        _row_on("4321", "2026-01-02", -200, "pharmacy"),
    ]
    _finish_account(SyncContext(c, _connection_row(), {}, None, 1), 2, SyncResult(rows=rows))
    assert [
        (int(entry[0]), entry[1])
        for entry in c.execute("SELECT amount, category_id FROM transactions ORDER BY id")
    ] == [(-100, 9), (-200, None)]
    c.close()


def test_account_since_reuses_the_cursor_only_for_a_pulled_account(
    tmp_path: Path,
) -> None:
    """
    Reuse the connection's cursor only where a pull already produced rows.

    The cursor belongs to the connection, but it only means something for an
    account that has been pulled through it: a freshly linked one has its whole
    history still missing.  Without the connection half of the filter a batch
    left by a deleted connection would lend its cursor to this one, and without
    the source half a workbook upload would be read as proof that the bank feed
    was already pulled.
    """
    c = _db(tmp_path)
    cursor = "2026-01-01T00:00:00"
    assert _account_since(c, 1, 2, cursor) is None
    for source in ("workbook", "import", "sheets"):
        c.execute(
            "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
            " VALUES (2, 1, ?, 't')",
            (source,),
        )
        c.commit()
        assert _account_since(c, 1, 2, cursor) is None
    _link_account(c, 3, "later", 2)
    c.execute(
        "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
        " VALUES (3, 1, 'sync', 't')",
    )
    c.commit()
    assert _account_since(c, 1, 2, cursor) is None
    assert _account_since(c, 1, 3, cursor) == cursor
    c.execute(
        "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
        " VALUES (2, 1, 'sync', 't')",
    )
    c.commit()
    assert _account_since(c, 1, 2, cursor) == cursor
    assert _account_since(c, 1, 2, None) is None
    c.close()


def test_route_rows_splits_a_feed_and_reports_only_the_stray_tail(
    tmp_path: Path,
) -> None:
    """
    Route each card to the account that bound it, reporting the unbound tail.

    Two distinct tails make the feed mixed, so the tail no account claims is
    handed back with the number of rows it carries.  A wider suffix window
    would invent a tail the bank never sent, and a missing binding read turns
    the bound card into a stray as well.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    _link_account(c, 3, "second", 2, "8888")
    routed, unmapped = _route_rows(
        c, 1, 2, [_sync_row("4321"), _sync_row("8888"), _sync_row("8888"), _sync_row("5150")]
    )
    assert {account_id: len(rows) for account_id, rows in routed.items()} == {2: 2, 3: 2}
    assert unmapped == {"5150": 1}
    c.close()


class _ScriptedRunner:
    """
    Stand in for the sync runner with a canned answer per pull.

    An ``Exception`` in the script is raised instead of returned, which is how
    a pull that reaches the bank's OTP step is simulated.
    """

    def __init__(self, script: list[SyncOutcome]) -> None:
        self.script = script
        self.requests: list[SyncRequest] = []

    def start(self, request: SyncRequest) -> SyncResult:
        self.requests.append(request)
        outcome = self.script[len(self.requests) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        rows, session = cast("tuple[list[SyncRow], dict[str, Cell] | None]", outcome)
        return SyncResult(rows=list(rows), session=session)


def _install_runner(
    monkeypatch: pytest.MonkeyPatch,
    script: list[SyncOutcome],
) -> _ScriptedRunner:
    runner = _ScriptedRunner(script)
    monkeypatch.setattr(conns, "get_runner", lambda: runner)
    return runner


def _context(c: dbmod.DatabaseConnection, **overrides: Cell) -> SyncContext:
    """
    Build a sync context for connection 1 owned by user 1.
    """
    return SyncContext(
        connection=c,
        row=_connection_row(**overrides),
        credentials={"phone": "+7"},
        session=None,
        user_id=1,
    )


def test_route_rows_keeps_a_longer_card_on_its_four_digit_tail(
    tmp_path: Path,
) -> None:
    """
    Compare bindings on the last four digits, not on a five-digit window.

    The bank sends the full PAN while the user records a four-digit tail, so the
    four least significant digits identify a card no matter how many digits the
    feed carries.  A window one digit too wide labels a five-digit card with the
    wrong tail, and the user is asked to bind a tail that was never printed.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2, "7777")
    stray_one = _sync_row("3456")
    stray_two = _sync_row("1345 6")
    routed, unmapped = _route_rows(c, 1, 2, [_sync_row("7777"), stray_one, stray_two])
    assert {account_id: len(rows) for account_id, rows in routed.items()} == {2: 2, 3: 1}
    assert unmapped == {"3456": 2}
    c.close()


def test_route_rows_reads_every_tail_from_a_multi_tail_binding(
    tmp_path: Path,
) -> None:
    """
    Read each card tail from a comma-separated binding, not the whole string.

    An account holding two cards lists both tails in one column, and each has to
    become its own binding.  Splitting on anything but the comma leaves the pair
    as a single tail that matches neither card, so every operation for both
    cards falls back to the synced account and both tails are reported unbound.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2, "3456,7890")
    routed, unmapped = _route_rows(c, 1, 2, [_sync_row("3456"), _sync_row("7890")])
    assert {account_id: len(rows) for account_id, rows in routed.items()} == {3: 2}
    assert unmapped == {}
    c.close()


def test_route_rows_falls_back_when_a_tail_is_bound_to_two_accounts(
    tmp_path: Path,
) -> None:
    """
    Keep a card on the pulled account when two accounts both claim its tail.

    Routing becomes ambiguous as soon as a second account binds the same tail,
    and guessing one of them moves money between cards at random.  Dropping the
    bound-tail lookup for a card that matched keeps the same fallback, though, so
    the lookup itself has to stay wired to the matched tail.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    _link_account(c, 3, "second", 2, "7777")
    _link_account(c, 4, "third", 3, "4321")
    routed, unmapped = _route_rows(c, 1, 2, [_sync_row("7777"), _sync_row("4321")])
    assert {account_id: len(rows) for account_id, rows in routed.items()} == {2: 1, 3: 1}
    assert unmapped == {"4321": 1}
    c.close()


def test_sync_accounts_carries_the_session_from_one_pull_to_the_next(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Pass a session on to the next account instead of pulling blind.

    One login serves every linked account, so a session the first pull returned
    has to reach the second request; a pull that returns none must not wipe the
    session an earlier one cached.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2)
    runner = _install_runner(
        monkeypatch,
        [
            ([_sync_row("4321")], {"token": "one"}),
            ([_sync_row("8888")], None),
        ],
    )
    accounts = [
        LinkedAccount(id=2, name="main", bank_ref=None),
        LinkedAccount(id=3, name="second", bank_ref=None),
    ]
    summaries, unmapped = _sync_accounts(_context(c), accounts)
    assert unmapped == {}
    assert [summary.account_id for summary in summaries] == [2, 3]
    assert [request.session for request in runner.requests] == [None, {"token": "one"}]
    c.close()


def test_sync_accounts_parks_the_login_on_the_account_that_asked_for_a_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Record which account the parked OTP belongs to before re-raising.

    The user posts the code to ``/sms`` and only the recorded account is
    resumed, so a parked login without that marker resumes the wrong card, and
    one that never reaches the database is lost when the request unwinds.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2)
    runner = _install_runner(
        monkeypatch,
        [
            ([_sync_row("4321")], None),
            SmsRequiredError(ConnectorChallenge(kind="code", prompt="Enter code")),
        ],
    )
    accounts = [
        LinkedAccount(id=2, name="main", bank_ref=None),
        LinkedAccount(id=3, name="second", bank_ref=None),
    ]
    with pytest.raises(SmsRequiredError):
        _sync_accounts(_context(c, last_sync=None), accounts)
    stored = c.execute(
        "SELECT status, pending_account_id FROM bank_connections WHERE id=1"
    ).fetchone()
    assert stored[0] == AWAITING_SMS
    assert stored[1] == 3
    assert [request.account_ref for request in runner.requests] == [None, None]
    c.close()


def test_sync_accounts_totals_the_unbound_tails_across_accounts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Add each pull's unbound tails to the total while keeping the routing.

    Account 3 has bound ``4444``, so both pulls send that card there and report
    only ``5150``: once per pull, because account 2's own pull leaves the tail
    unbound as well.  Overwriting instead of adding reports only the last pull's
    count, keying the total on the wrong tail collapses both entries into one
    the user cannot act on, and a pull that stopped routing would quietly send
    both ``4444`` rows to the account the sync was asked for.
    """
    c = _db(tmp_path)
    _link_account(c, 3, "second", 2, "4444")
    stray_one = _row_on("5150", "2026-01-01", -100, "alpha")
    stray_two = _row_on("4444", "2026-01-02", -200, "beta")
    stray_three = _row_on("5150", "2026-01-03", -300, "gamma")
    stray_four = _row_on("4444", "2026-01-04", -400, "delta")
    _install_runner(
        monkeypatch,
        [([stray_one, stray_two], None), ([stray_three, stray_four], None)],
    )
    accounts = [
        LinkedAccount(id=2, name="main", bank_ref=None),
        LinkedAccount(id=3, name="second", bank_ref=None),
    ]
    _summaries, unmapped = _sync_accounts(_context(c), accounts)
    assert unmapped == {"5150": 2}
    assert [entry[:3] for entry in _batch_rows(c)] == [(2, 1, 0), (3, 1, 0), (3, 2, 0)]
    c.close()


def test_fail_logs_the_connection_and_the_error_it_ran_into(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Report which connection failed and why, then hide the reason from the client.

    The log line is the only place the connector's own message survives, and the
    HTTP body has to carry the sanitized sentence instead.  Losing the connection
    id or the error from the log makes a failing sync untraceable, and leaking
    ``str(error)`` into the response would expose connector internals.
    """
    c = _db(tmp_path)
    caplog.set_level("WARNING", logger="monori.server.app.routers.connections")
    with pytest.raises(HTTPException) as raised:
        _fail(c, _connection_row(), PublicConnectorError("the bank said no"))
    message = "the bank said no"
    assert raised.value.status_code == 502
    assert raised.value.detail == message
    stored = c.execute("SELECT status, last_error FROM bank_connections WHERE id=1").fetchone()
    assert stored[0] == "error"
    assert stored[1] == message
    assert caplog.records
    line = caplog.records[-1].getMessage()
    assert "1" in line
    assert message in line
    assert caplog.records[-1].levelname == "WARNING"
    c.close()
