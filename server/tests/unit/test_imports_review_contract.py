# Copyright (c) 2026
"""
Pin the account detection, preview review and duplicate marking contracts.

Each helper is exercised with exact-value outcomes: assigned account ids,
predicted category/comment pairs, verbatim error responses and duplicate
flags including in-batch repeats against previously committed hashes.
"""

import dataclasses
import sqlite3
from collections.abc import Iterator

import pytest
from fastapi import HTTPException

from monori.server.app.card_routing import CardRoutes
from monori.server.app.db import schema_sql
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import ImportRow, tx_hash
from monori.server.app.routers import imports as imports_mod
from monori.server.app.routers.imports import (
    _detect_row_accounts,
    _mark_duplicates,
    _review,
    _validate_import_categories,
)
from monori.server.app.routers.imports_models import CommitRow
from monori.server.app.rules import Engine, Rules

TRANSACTION_SOURCE = TransactionSource.IMPORT


def _engine(signs: dict[int, int] | None = None) -> Engine:
    return Engine(
        document=Rules(revision=0, rules=[]),
        signs={} if signs is None else signs,
        keywords=[],
        accounts=set(),
    )


def _import_row(card: str, currency: str = "RUB", account_id: int | None = None) -> ImportRow:
    return ImportRow(
        date="2025-06-01",
        amount=-100,
        description="d",
        bank_category="",
        mcc="",
        card=card,
        account_id=account_id,
        category_id=None,
        duplicate=False,
        hash="",
        currency=currency,
        comment="",
    )


def test_detect_row_accounts_keeps_only_unique_compatible_owners() -> None:
    routes = CardRoutes(
        currencies={11: "RUB", 12: "USD", 13: "RUB", 14: "RUB"},
        bindings={"12345678": {11}, "9999": {11, 14}, "2222": {12}},
    )
    rows = [
        _import_row("*1234 5678"),
        _import_row("0000 1111"),
        _import_row("card 9999"),
        _import_row("00002222"),
    ]
    _detect_row_accounts(routes, rows, 13)
    assert [row.account_id for row in rows] == [11, 13, None, None]


def test_detect_row_accounts_without_fallback_leaves_rows_unset() -> None:
    routes = CardRoutes(currencies={11: "RUB"}, bindings={"1234": {11}})
    rows = [_import_row("5678"), _import_row("1234")]
    _detect_row_accounts(routes, rows, None)
    assert [row.account_id for row in rows] == [None, 11]


@dataclasses.dataclass
class _RowSpec:
    comment: str | None = None
    duplicate: bool | None = None
    category_manual: bool = True
    predicted_category_id: int | None = None


def _commit_row(amount: int, category_id: int | None, spec: _RowSpec | None = None) -> CommitRow:
    s = spec or _RowSpec()
    return CommitRow(
        date="2025-06-01",
        amount=amount,
        description="d",
        category_id=category_id,
        comment=s.comment,
        duplicate=s.duplicate,
        category_manual=s.category_manual,
        predicted_category_id=s.predicted_category_id,
    )


def test_validate_import_categories_accepts_matching_manual_choices() -> None:
    rules = _engine({5: 1, 6: -1})
    rows = [
        _commit_row(100, 5),
        _commit_row(-100, 6),
        _commit_row(0, 5),
        _commit_row(0, 6),
        _commit_row(100, 5, _RowSpec(comment="imported")),
    ]
    _validate_import_categories(rules, rows)


def test_validate_import_categories_rejects_stale_duplicate_rows() -> None:
    rules = _engine({5: 1})
    with pytest.raises(HTTPException) as err:
        _validate_import_categories(rules, [_commit_row(100, 5, _RowSpec(duplicate=True))])
    assert err.value.status_code == 409
    assert err.value.detail == ("Reopen the original statement to refresh the import preview.")


def test_validate_import_categories_skips_automatic_and_keeps_undecided_rows() -> None:
    rules = _engine({5: 1, 99: -1})
    rows = [
        _commit_row(
            100, 5, _RowSpec(comment="auto", predicted_category_id=5, category_manual=False)
        ),
        _commit_row(100, None),
        _commit_row(
            100, 5, _RowSpec(comment="auto", predicted_category_id=99, category_manual=False)
        ),
    ]
    _validate_import_categories(rules, rows)


def test_validate_import_categories_reports_unknown_categories() -> None:
    rules = _engine({5: 1})
    with pytest.raises(HTTPException) as err:
        _validate_import_categories(rules, [_commit_row(100, 7)])
    assert err.value.status_code == 400
    assert err.value.detail == "unknown category"


def test_validate_import_categories_pins_the_sign_rules_verbatim() -> None:
    rules = _engine({5: 1, 6: -1})
    for amount, category_id, message in [
        (1, 6, "income transaction requires an income category"),
        (-1, 5, "expense transaction requires an expense category"),
    ]:
        with pytest.raises(HTTPException) as err:
            _validate_import_categories(rules, [_commit_row(amount, category_id)])
        assert err.value.status_code == 400
        assert err.value.detail == message


def test_validate_import_categories_checks_every_later_row_after_a_skip() -> None:
    rules = _engine({5: 1})
    rows = [
        _commit_row(100, None),
        _commit_row(100, 5, _RowSpec(duplicate=False)),
    ]
    with pytest.raises(HTTPException) as err:
        _validate_import_categories(rules, rows)
    assert err.value.detail == ("Reopen the original statement to refresh the import preview.")


def test_review_assigns_predictions_and_delegates_duplicate_marking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = sqlite3.connect(":memory:")
    rules = _engine({5: 1})
    rows = [
        _import_row("1234", account_id=11),
        _import_row("5678", account_id=12),
    ]
    captured: list[tuple[str, object, ...]] = []

    def _load_engine(c: sqlite3.Connection, uid: int) -> Engine:
        captured.append(("load", c, uid))
        return rules

    def _predict_action(
        r: Engine, row: ImportRow, account_id: int | None, source: TransactionSource
    ) -> tuple[int | None, str | None]:
        captured.append(("predict", r, row, account_id, source))
        if row.card == "1234":
            return 5, "rule one"
        return None, "no rule"

    def _mark(c: sqlite3.Connection, marked_rows: list[ImportRow]) -> None:
        captured.append(("mark", c, marked_rows))

    monkeypatch.setattr(imports_mod, "load_engine", _load_engine)
    monkeypatch.setattr(imports_mod, "predict_action", _predict_action)
    monkeypatch.setattr(imports_mod, "_mark_duplicates", _mark)

    _review(connection, 3, rows)
    assert (rows[0].category_id, rows[0].comment) == (5, "rule one")
    assert (rows[1].category_id, rows[1].comment) == (None, "no rule")
    assert [call[0] for call in captured] == [
        "load",
        "predict",
        "predict",
        "mark",
    ]
    assert captured[0][1:] == (connection, 3)
    assert captured[1][1:] == (rules, rows[0], 11, TRANSACTION_SOURCE)
    assert captured[2][1:] == (rules, rows[1], 12, TRANSACTION_SOURCE)
    assert captured[3][1:] == (connection, rows)


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(schema_sql())
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (1, 'a@example.com', 'a@example.com', 'hash', '2026-01-01')"
    )
    c.execute("INSERT INTO accounts (id, user_id, name) VALUES (11, 1, 'A'), (12, 1, 'B')")
    d_hash = tx_hash(11, "2025-06-01", -100, "d")
    e_hash = tx_hash(11, "2025-06-02", -100, "e")
    c.execute(
        "INSERT INTO transactions (account_id, date, amount, description, hash)"
        " VALUES (11, '2025-06-01', -100, 'd', ?), (11, '2025-06-02', -100, 'e', ?)",
        (d_hash, e_hash),
    )
    c.execute(
        "INSERT INTO transactions (account_id, date, amount, description, hash)"
        " VALUES (12, '2025-06-03', -100, 'd', ?)",
        (tx_hash(12, "2025-06-03", -100, "d"),),
    )
    return c


def test_mark_duplicates_counts_existing_and_in_batch_occurrences(
    db: sqlite3.Connection,
) -> None:

    rows = [
        _import_row("1", account_id=11),
        _import_row("4"),
        _import_row("2", account_id=11),
        _import_row("3", account_id=12),
    ]
    _mark_duplicates(db, rows)
    expected_11 = tx_hash(11, "2025-06-01", -100, "d")
    assert [(row.account_id, row.hash, row.duplicate) for row in rows] == [
        (11, expected_11, True),
        (None, "", False),
        (11, expected_11, False),
        (12, tx_hash(12, "2025-06-01", -100, "d"), False),
    ]


def test_mark_duplicates_serves_repeated_hashes_only_while_supply_lasts(
    db: sqlite3.Connection,
) -> None:

    c = db
    c.execute(
        "INSERT INTO transactions (account_id, date, amount, description, hash)"
        " VALUES (11, '2025-06-04', -100, 'd', ?)",
        (tx_hash(11, "2025-06-01", -100, "d"),),
    )
    rows = [_import_row("other", account_id=12, currency="")] + [
        _import_row(str(i), account_id=11) for i in range(4)
    ]
    _mark_duplicates(c, rows)
    assert [row.duplicate for row in rows] == [False, True, True, False, False]
    assert [row.hash for row in rows[1:]] == [
        tx_hash(11, "2025-06-01", -100, "d"),
    ] * 4
