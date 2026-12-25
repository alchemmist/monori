# Copyright (c) 2026
"""
Unit coverage for the connection helper routines.

These tests pin behaviour that survives HTTP routing: the status code and
detail carried on the ``HTTPException`` raised by the guard helpers, the
longest-suffix-wins rule in card-tail matching, and the field mapping done
when a persisted row is serialised for the API.  Each assertion is written so
that flipping the value it guards -- a different status, a dropped field, a
different message -- turns the test red rather than relying on incidental
substring matches.
"""

import sqlite3
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
import monori.server.app.routers.connections as conns
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.base import (
    Connector,
    ConnectorParam,
    PublicConnectorError,
    SyncResult,
    SyncRow,
)
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.importer import tx_hash
from monori.server.app.rates import store_rates
from monori.server.app.routers.connections import (
    ConnectionRow,
    LinkedAccount,
    _account_since,
    _creds,
    _fail,
    _finish_account,
    _match_tail,
    _require_account_refs,
    _require_crypto,
    _route_rows,
    _serialize_connection,
    _validate_credentials,
)
from monori.server.tests.db_rows import postgres_row

KEYRING = ("tbank", "playwright")
INSERT_SQL = (
    "INSERT INTO import_batches (account_id, connection_id, source, created_at)"
    " VALUES (2, 1, 'sync', 't')"
)


type Cell = int | float | str | bytes | None


def _row(**overrides: Cell) -> ConnectionRow:
    """
    Build a disconnected connection row, overriding the named fields.

    ``overrides`` carries the scalar fields a test cares about; every other
    field falls back to a neutral disconnected default.
    """
    fields: dict[str, Cell] = {
        "id": 7,
        "bank": "tbank",
        "kind": "playwright",
        "credentials_encrypted": None,
        "session_encrypted": None,
        "last_sync": None,
        "pending_account_id": None,
        "last_error": None,
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    fields.update(overrides)
    return ConnectionRow(status=ConnectionStatus.DISCONNECTED, **fields)


def _stub_connector(
    monkeypatch: pytest.MonkeyPatch,
    connection_params: list[ConnectorParam],
    account_params: list[ConnectorParam],
) -> None:
    class StubConnector(Connector):
        bank = "stub"
        kind = "stub"
        connection_params: ClassVar[list[ConnectorParam]]
        account_params: ClassVar[list[ConnectorParam]]

    StubConnector.connection_params = connection_params
    StubConnector.account_params = account_params
    monkeypatch.setattr(connectors, "get_connector_class", lambda _bank, _kind: StubConnector)


def _stub_paramless_connector(monkeypatch: pytest.MonkeyPatch) -> None:
    class ParamlessConnector(Connector):
        bank = "bare"
        kind = "bare"

    monkeypatch.setattr(connectors, "get_connector_class", lambda _bank, _kind: ParamlessConnector)


def _sync_row(card: str) -> SyncRow:
    return SyncRow(
        date="2026-01-01",
        amount=-100,
        description="purchase",
        bank_category="",
        mcc="",
        card=card,
    )


def _bind_tails(c: dbmod.DatabaseConnection, account_id: int, tails: str) -> None:
    c.execute("UPDATE accounts SET card_tails=? WHERE id=?", (tails, account_id))
    c.commit()


def test_route_rows_reports_every_unbound_tail_in_an_all_stray_feed(tmp_path: Path) -> None:
    """
    Report each unbound tail when no row matches a bound card.

    Two distinct, unbound tails make the feed genuinely ambiguous, so both
    are handed back to the user rather than being silently merged.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("9999"), _sync_row("8888")])
    assert set(routed) == {2}
    assert unmapped == {"9999": 1, "8888": 1}
    c.close()


def test_route_rows_stays_quiet_when_no_row_carries_a_card(tmp_path: Path) -> None:
    """
    Keep quiet when rows carry no digits, and when every row shares one tail.

    The no-digit rows produce no tail at all, and the two-digit/longer pair
    collapses to a single distinct tail; neither case is a mixed feed, so
    nothing is reported back.
    """
    c = _db(tmp_path)
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row(""), _sync_row("   ")])
    assert set(routed) == {2}
    assert unmapped == {}
    _bind_tails(c, 2, "1234")
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("1234"), _sync_row("01234")])
    assert set(routed) == {2}
    assert unmapped == {}
    c.close()


def test_route_routes_a_fully_bound_feed_to_the_linked_account(tmp_path: Path) -> None:
    c = _db(tmp_path)
    _bind_tails(c, 2, "4321")
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("4321"), _sync_row("x4321")])
    assert set(routed) == {2}
    assert unmapped == {}
    c.close()


def test_route_rows_never_matches_a_tail_for_a_card_without_digits(
    tmp_path: Path,
) -> None:
    """
    Keep card-less operations on the synced account even when a card is bound.

    An empty digit string counts as a suffix of every stored tail, so a matcher
    that asks the binding table anyway would move each card-less operation onto
    whichever account owns a tail and would report nothing to fix.
    """
    c = _db(tmp_path)
    c.execute("INSERT INTO accounts (id, user_id, name, sort) VALUES (3, 1, 'acc3', 2)")
    _bind_tails(c, 3, "3456")
    routed, unmapped, _currencies = _route_rows(
        c, 1, 2, [_sync_row("card-unknown"), _sync_row("3456")]
    )
    assert sorted(routed) == [2, 3]
    assert [r.card for r in routed[3]] == ["3456"]
    assert [r.card for r in routed[2]] == ["card-unknown"]
    assert unmapped == {}
    c.close()


def test_route_rows_suppresses_unmapped_for_a_single_distinct_tail(tmp_path: Path) -> None:
    """
    Suppress unmapped tails while every row shares one card tail.

    A longer card number still matches its bound 4-digit tail; a single
    distinct tail means the card is unambiguous, so nothing is reported.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "1234")
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("01234")])
    assert set(routed) == {2}
    assert unmapped == {}
    c.close()


def test_route_rows_reports_a_stray_tail_beside_a_bound_single_card(tmp_path: Path) -> None:
    """
    Treat a bound card plus one stray tail as a mixed feed.

    Two distinct tails means the feed is genuinely mixed, so the unbound
    tail is reported back rather than merged.
    """
    c = _db(tmp_path)
    _bind_tails(c, 2, "1234")
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("01234"), _sync_row("9999")])
    assert set(routed) == {2}
    assert unmapped == {"9999": 1}
    c.close()


def test_route_rows_routes_each_card_to_its_bound_account(tmp_path: Path) -> None:
    c = _db(tmp_path)
    c.execute("INSERT INTO accounts (id, user_id, name, sort) VALUES (3, 1, 'acc3', 2)")
    _bind_tails(c, 2, "4321")
    _bind_tails(c, 3, "8888")
    c.commit()
    routed, unmapped, _currencies = _route_rows(c, 1, 2, [_sync_row("4321"), _sync_row("8888")])
    assert set(routed) == {2, 3}
    assert unmapped == {}
    assert len(routed[3]) == 1
    c.close()


def test_require_crypto_raises_when_key_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conns.crypto, "available", lambda: False)
    with pytest.raises(HTTPException) as excinfo:
        _require_crypto()
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == (
        "MONORI_ENCRYPTION_KEY is not set; bank connections are disabled"
    )


def test_require_crypto_passes_through_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conns.crypto, "available", lambda: True)
    _require_crypto()


def test_creds_rejects_connection_without_credentials() -> None:
    with pytest.raises(HTTPException) as excinfo:
        _creds(_row(credentials_encrypted=None))
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "connection has no credentials"


def test_creds_returns_decrypted_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conns.crypto, "decrypt", lambda _blob: {"phone": "+7"})
    assert _creds(_row(credentials_encrypted=b"blob")) == {"phone": "+7"}


def test_validate_credentials_maps_unknown_connector_to_400() -> None:
    with pytest.raises(HTTPException) as excinfo:
        _validate_credentials("nope", "nope", {})
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "no connector registered for nope/nope"


def test_validate_credentials_lists_every_missing_required_param() -> None:
    with pytest.raises(HTTPException) as excinfo:
        _validate_credentials(*KEYRING, {})
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "missing credentials: ['phone', 'password']"


def test_validate_credentials_rejects_blank_required_param() -> None:
    with pytest.raises(HTTPException) as excinfo:
        _validate_credentials(*KEYRING, {"phone": "  ", "password": "pw"})
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == "missing credentials: ['phone']"


def test_validate_credentials_accepts_complete_credentials() -> None:
    _validate_credentials(*KEYRING, {"phone": "+7", "password": "pw"})


def test_validate_credentials_treats_a_paramless_connector_as_satisfied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_paramless_connector(monkeypatch)
    _validate_credentials("bare", "bare", {})


def test_validate_credentials_ignores_optional_params(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_connector(monkeypatch, [ConnectorParam(name="note", required=False)], [])
    _validate_credentials("stub", "stub", {})


def test_validate_credentials_falls_back_when_a_connector_omits_the_attribute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Treat a connector without the parameter attribute as one that needs nothing.

    The connector base class declares both parameter lists, so the defensive
    default is only exercised by a hand-written connector that drops the
    attribute.  Deleting it here proves the lookup still yields something the
    loop can walk instead of aborting the request on the way in.
    """
    _stub_paramless_connector(monkeypatch)
    monkeypatch.delattr(connectors.Connector, "connection_params")
    _validate_credentials("bare", "bare", {})


def test_require_account_refs_falls_back_when_a_connector_omits_the_attribute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Let a connector without account parameters sync without bank references.

    The guard only fires for connectors that insist on a reference, so an
    attribute-less connector has to read as asking for nothing; a fallback that
    stops being walkable turns this ordinary sync into a server error.
    """
    _stub_paramless_connector(monkeypatch)
    monkeypatch.delattr(connectors.Connector, "account_params")
    _require_account_refs(_row(), [LinkedAccount(id=1, name="First", bank_ref=None)])


def test_serialize_connection_mirrors_the_persisted_row() -> None:
    row = _row(
        last_sync="2026-02-01T10:00:00",
        last_error="boom",
        credentials_encrypted=b"secret-blob",
    )
    response = _serialize_connection(row)
    assert response.id == row.id
    assert response.bank == "tbank"
    assert response.kind == "playwright"
    assert response.status is ConnectionStatus.DISCONNECTED
    assert response.last_sync == "2026-02-01T10:00:00"
    assert response.last_error == "boom"
    assert response.has_credentials is True
    assert response.created_at == "2026-01-01T00:00:00"
    assert response.updated_at == "2026-01-01T00:00:00"


def test_serialize_connection_reports_absent_credentials_and_errors() -> None:
    response = _serialize_connection(_row(credentials_encrypted=None, last_error=None))
    assert response.has_credentials is False
    assert response.last_sync is None
    assert response.last_error is None


def test_match_tail_prefers_the_longest_matching_binding() -> None:
    bound = {"1234": {1}, "1111234": {2}}
    assert _match_tail(bound, "1111234") == "1111234"
    assert _match_tail(bound, "90001234") == "1234"
    assert _match_tail(bound, "1234") == "1111234"
    assert _match_tail(bound, "99991234") == "1234"
    assert _match_tail({"4321": {5}}, "card 4321") == "4321"


def test_match_tail_returns_none_without_a_binding() -> None:
    assert _match_tail({"1234": {1}}, "9999") is None
    assert _match_tail({}, "1234") is None


def test_fail_sanitizes_internal_errors_but_keeps_public_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[int, str | None]] = []

    def fake_mark_error(_c: dbmod.DatabaseConnection, cid: int, message: str | None) -> None:
        seen.append((cid, message))

    monkeypatch.setattr(conns, "_mark_error", fake_mark_error)

    with pytest.raises(HTTPException) as excinfo:
        _fail(sqlite3.connect(":memory:"), 42, RuntimeError("raw internal traceback"))
    assert excinfo.value.status_code == 502
    assert excinfo.value.detail == conns.SYNC_FAILED
    assert seen == [(42, conns.SYNC_FAILED)]

    seen.clear()
    with pytest.raises(HTTPException) as excinfo:
        _fail(sqlite3.connect(":memory:"), 7, PublicConnectorError("bank said no"))
    assert excinfo.value.status_code == 502
    assert excinfo.value.detail == "bank said no"
    assert seen == [(7, "bank said no")]


def test_require_account_refs_allows_missing_bank_ref_when_not_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_connector(monkeypatch, [], [])
    accounts = [LinkedAccount(id=1, name="A", bank_ref=None)]
    _require_account_refs(_row(), accounts)


def test_require_account_refs_rejects_missing_bank_ref_when_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_connector(monkeypatch, [], [ConnectorParam(name="account", required=True)])
    accounts = [
        LinkedAccount(id=1, name="Alpha", bank_ref="  "),
        LinkedAccount(id=2, name="Beta", bank_ref=None),
    ]
    with pytest.raises(HTTPException) as excinfo:
        _require_account_refs(_row(), accounts)
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == (
        "these accounts need a bank account id before syncing: ['Alpha', 'Beta']"
    )


def _connection_db(tmp_path: Path) -> dbmod.DatabaseConnection:
    c = dbmod.connect(str(tmp_path / "connections.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    c.execute(
        "INSERT INTO bank_connections (id, user_id, bank, kind, created_at, updated_at)"
        " VALUES (1, 1, 'tbank', 'playwright', 't', 't')",
    )
    c.commit()
    return c


def _db(tmp_path: Path) -> dbmod.DatabaseConnection:
    c = _connection_db(tmp_path)
    c.execute("INSERT INTO accounts (id, user_id, name, sort) VALUES (2, 1, 'acc', 1)")
    c.commit()
    return c


def test_account_since_returns_none_without_a_prior_sync(tmp_path: Path) -> None:
    c = _db(tmp_path)
    assert _account_since(c, 1, 2, "2026-01-01T00:00:00") is None
    c.close()


def test_account_since_returns_none_when_cursor_absent(tmp_path: Path) -> None:
    c = _db(tmp_path)
    c.execute(INSERT_SQL)
    c.commit()
    assert _account_since(c, 1, 2, None) is None
    c.close()


def test_account_since_reuses_cursor_only_after_a_prior_sync(tmp_path: Path) -> None:
    c = _db(tmp_path)
    c.execute(INSERT_SQL)
    c.commit()
    assert _account_since(c, 1, 2, "2026-01-01T00:00:00") == "2026-01-01T00:00:00"
    assert _account_since(c, 1, 99, "2026-01-01T00:00:00") is None
    c.close()


def test_currency_routing_preserves_overrides_batches_and_redelivery_counts(tmp_path: Path) -> None:
    c = _connection_db(tmp_path)
    try:
        c.row_factory = postgres_row
        c.execute("UPDATE users SET base_currency='EUR'")
        c.execute(
            "INSERT INTO accounts (id,user_id,name,currency,card_tails,sort)"
            " VALUES (2,1,'Dollars','USD','1111,2222',1), (1,1,'Lari','GEL','3333',0)"
        )
        store_rates(c, "2026-07-01", {"USD": 80, "GEL": 20, "EUR": 160})
        c.executemany(
            "INSERT INTO transactions (date,amount,currency,base_amount,description,"
            " account_id,hash,source)"
            " VALUES ('2026-07-01',?,'USD',?,?,2,?,?)",
            [
                (100, 50, "Usual", "seed", "import"),
                (300, 150, "Bound", tx_hash(2, "2026-07-01", 300, "Bound", "USD"), "manual"),
            ],
        )
        rows = [
            SyncRow("2026-07-01", amount, description, "", "", card, currency=currency)
            for card, currency, description, amount in [
                ("99991234", None, "Usual", 100),
                ("99991234", None, "Usual", 100),
                ("88882345", None, "Other", 200),
                ("3333", None, "Lari", 400),
                ("3333", "EUR", "Foreign", 100),
                ("2222", None, "Bound", 300),
            ]
        ]
        c.commit()
        summaries, unmapped = _finish_account(c, _row(id=1), 2, SyncResult(rows), 1)
        assert unmapped == {"1234": 2, "2345": 1}
        assert [(r.account_id, r.inserted, r.skipped) for r in summaries] == [(2, 2, 2), (1, 2, 0)]
        for summary in summaries:
            assert (
                c.execute(
                    "SELECT COUNT(*) FROM transactions WHERE batch_id=?", (summary.batch_id,)
                ).fetchone()[0]
                == summary.inserted
            )
        assert [
            tuple(r)
            for r in c.execute(
                "SELECT description,currency,base_amount FROM transactions"
                " WHERE source='sync' ORDER BY id"
            )
        ] == [
            ("Usual", "USD", 50),
            ("Other", "USD", 100),
            ("Lari", "GEL", 50),
            ("Foreign", "EUR", 100),
        ]
        repeated, _ = _finish_account(c, _row(id=1), 2, SyncResult(rows), 1)
        assert [(r.account_id, r.inserted, r.skipped) for r in repeated] == [(2, 0, 6)]
        assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 6
    finally:
        c.close()
