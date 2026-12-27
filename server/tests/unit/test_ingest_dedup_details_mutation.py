# Copyright (c) 2026
"""Cover ingest dedup identity helpers: bank refs, posting windows, card refs."""

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import monori.server.app.db as dbmod
from monori.server.app.connectors.base import SyncRow
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import masked_card
from monori.server.app.ingest import (
    _apply_missing_details,
    _bank_id,
    _compatible_card_ref,
    _compatible_detail,
    _posting_end,
    _StoredDetail,
    period_deltas,
    predict_action,
)
from monori.server.app.rules import Condition, Engine, Group, Rule, Rules


def row(**overrides: object) -> SyncRow:
    values = {
        "date": "2026-03-10T09:00:00",
        "amount": -1000,
        "description": "Coffee Shop",
        "bank_category": "",
        "mcc": "",
        "card": "2200 77** **** 1111",
        "bank_operation": "op-1",
    }
    values.update(overrides)
    return SyncRow(**values)  # type: ignore[arg-type]


def stored(stamp: str = "2026-03-10T09:00:00", **overrides: object) -> _StoredDetail:
    values = {
        "identity": 1,
        "stamp": stamp,
        "card": "2200 77** **** 1111",
        "ref": "op-1",
        "currency": "RUB",
        "default": "RUB",
    }
    values.update(overrides)
    return _StoredDetail(**values)  # type: ignore[arg-type]


def test_bank_id_ignores_yandex_pay_history_tokens() -> None:
    assert _bank_id(row(bank_operation="yandex_pay:history:page-2")) is None
    assert _bank_id(row(bank_operation="tbank:op-9")) == "tbank:op-9"
    assert _bank_id(row(bank_operation=None)) is None


def test_posting_end_extends_by_one_day_until_the_maximum_date() -> None:
    assert _posting_end(["2026-03-10"]) == "2026-03-11"
    assert _posting_end(["2026-03-09", "2026-03-10"]) == "2026-03-11"
    assert _posting_end([date.max.isoformat()]) == "9999-12-31"


def test_card_ref_never_links_two_known_identities() -> None:
    assert _compatible_card_ref(row(bank_operation="a"), "a", {"a"}) is True
    assert _compatible_card_ref(row(bank_operation="a"), "b", {"a"}) is False


def test_card_ref_links_the_same_bank_identity() -> None:
    assert _compatible_card_ref(row(bank_operation="a"), "b", set()) is False
    assert _compatible_card_ref(row(bank_operation="a"), "a", set()) is True


def test_card_ref_always_links_anonymous_rows() -> None:
    assert _compatible_card_ref(row(bank_operation=None), "anything", set()) is True
    assert _compatible_card_ref(row(bank_operation="a"), None, set()) is True


def test_card_ref_ignores_history_tokens_when_matching_refs() -> None:
    # A history token stored as a ref identifies navigation, not an operation,
    # so it must not block linking a real operation id.
    assert _compatible_card_ref(row(bank_operation="a"), "yandex_pay:history:x", set()) is True


def test_detail_requires_the_same_currency() -> None:
    assert _compatible_detail(row(currency="USD"), stored(), set()) is False
    assert _compatible_detail(row(currency=""), stored(), set()) is True
    # The stored currency already trumps the stored default.
    assert (
        _compatible_detail(row(currency=""), stored(currency="RUB", default="RUB"), set()) is True
    )


def test_detail_requires_the_same_masked_card() -> None:
    assert _compatible_detail(row(card="2200 77** **** 2222"), stored(), set()) is False
    assert _compatible_detail(row(card=""), stored(), set()) is True
    assert _compatible_detail(row(card="2200 77** **** 1111"), stored(card=""), set()) is True


def test_detail_tolerates_sub_second_stamp_differences() -> None:
    assert (
        _compatible_detail(
            row(date="2026-03-10T09:00:00.5"), stored("2026-03-10T09:00:00.9"), set()
        )
        is True
    )
    assert (
        _compatible_detail(row(date="2026-03-10T09:00:01"), stored("2026-03-10T09:00:00"), set())
        is False
    )


def test_detail_treats_midnight_and_missing_time_as_unknown() -> None:
    assert (
        _compatible_detail(row(date="2026-03-10T00:00:00"), stored("2026-03-10T09:00:00"), set())
        is True
    )
    assert (
        _compatible_detail(row(date="2026-03-10"), stored("2026-03-10T09:00:00", ref=None), set())
        is True
    )
    assert (
        _compatible_detail(row(date="2026-03-10T09:00:00"), stored("2026-03-10T10:00:00"), set())
        is False
    )


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')"
    )
    uid = c.execute("SELECT id FROM users").fetchone()["id"]
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'T-Bank', 'card', 'RUB', 1)",
        (uid,),
    )
    aid = c.execute("SELECT id FROM accounts").fetchone()["id"]
    base = (
        "INSERT INTO transactions (id, date, amount, description, bank_category, mcc, hash,"
        " account_id, source, currency, card, bank_operation)"
        " VALUES (?, '2026-03-10', -1000, 'Coffee Shop', '', '', ?, ?, 'sync', 'RUB', ?, ?)"
    )
    c.execute(base, (1, f"h-{aid}-1", aid, "2200 77** **** 1111", "op-1"))
    c.execute(base, (2, f"h-{aid}-2", aid, "", None))
    c.commit()
    try:
        yield c
    finally:
        c.close()


def test_apply_missing_details_never_overwrites_existing_values(db: sqlite3.Connection) -> None:
    frequencies: dict[str, int] = {}
    frequencies["op-9"] = 1
    # The stored detail keeps its own identity: the update must only fill the
    # row with no bank_operation at all.
    pairs = [
        (row(bank_operation="op-9"), stored(stamp="2026-03-10T09:00:00", identity=2, ref=None)),
    ]
    _apply_missing_details(db, pairs, frequencies)
    kept = db.execute("SELECT bank_operation FROM transactions WHERE id=1").fetchone()
    filled = db.execute("SELECT bank_operation FROM transactions WHERE id=2").fetchone()
    assert kept["bank_operation"] == "op-1"
    assert filled["bank_operation"] == "op-9"


def test_apply_missing_details_skips_ambiguous_references(db: sqlite3.Connection) -> None:
    frequencies: dict[str, int] = {}
    frequencies["op-9"] = 2
    pairs = [
        (
            row(bank_operation="op-9", card=""),
            stored(stamp="2026-03-10T09:00:00", identity=2, ref=None),
        )
    ]
    _apply_missing_details(db, pairs, frequencies)
    row_now = db.execute("SELECT bank_operation FROM transactions WHERE id=2").fetchone()
    assert row_now["bank_operation"] is None


def test_apply_missing_details_fills_empty_cards(db: sqlite3.Connection) -> None:
    frequencies: dict[str, int] = {}
    pairs = [(row(bank_operation=None), stored(stamp="2026-03-10T09:00:00", identity=2, card=""))]
    _apply_missing_details(db, pairs, frequencies)
    row_now = db.execute("SELECT card FROM transactions WHERE id=2").fetchone()
    assert row_now["card"] == masked_card("2200 77** **** 1111")

    def condition(field: str, op: str, value: str) -> Condition:
        return Condition(field=field, op=op, value=value)

    def build(condition_node: Condition, category: int) -> Engine:
        document = Rules(
            version=1,
            revision=1,
            rules=[
                Rule(
                    id="r",
                    name="r",
                    enabled=True,
                    when=Group(mode="all", nodes=[condition_node]),
                    category=category,
                )
            ],
        )
        return Engine(document=document, signs={category: -1}, keywords=[], accounts={7})

    source_row = row(mcc="5812", date="2026-03-10")
    assert (
        predict_action(
            build(condition("mcc", "equals", "5812"), 3), source_row, 7, TransactionSource.SYNC
        )[0]
        == 3
    )
    assert (
        predict_action(
            build(condition("date", "equals", "2026-03-10"), 4),
            source_row,
            7,
            TransactionSource.SYNC,
        )[0]
        == 4
    )
    assert (
        predict_action(
            build(condition("account", "equals", "7"), 5),
            source_row,
            7,
            TransactionSource.SYNC,
        )[0]
        == 5
    )
    assert (
        predict_action(
            build(condition("bank_category", "equals", "Jollibee"), 6),
            row(mcc="5812", date="2026-03-10", bank_category="Jollibee"),
            7,
            TransactionSource.SYNC,
        )[0]
        == 6
    )


def test_period_deltas_group_hinted_occurrences_by_calendar_day() -> None:
    connection = MagicMock()
    connection.execute.return_value = [
        {
            "id": 1,
            "account_currency": "RUB",
            "card": "",
            "currency": "RUB",
            "account_id": 1,
            "origin": 1,
            "date": "2024-02-29T12:30:00",
            "amount": -200,
            "description": "Cafe",
            "bank_operation": "tbank:1",
            "n": 1,
        }
    ]
    replayed = SyncRow("2024-02-29T09:15:00", -200, "Cafe", "", "", "", bank_operation="tbank:1")
    result = period_deltas(connection, {1: [replayed]}, uid=1, cid=1, source_id=1)
    # The same-day replay must be reserved: nothing new to insert.
    assert result[1].rows == []
    assert result[1].skipped == 1


def test_detail_honors_a_known_linked_identity() -> None:
    assert _compatible_detail(row(bank_operation="b"), stored(ref="b"), {"b"}) is True
    assert _compatible_detail(row(bank_operation="b"), stored(ref="c"), {"b"}) is False
