# Copyright (c) 2026
import pathlib
import re
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import monori.server.app.db as dbmod
from monori.server.app.connectors.base import SyncRow
from monori.server.app.db_records import RowTypeError
from monori.server.app.deps import snapshot
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import CategoryRule, tx_hash
from monori.server.app.ingest import (
    INSERT_SQL,
    categorize_rows,
    commit_rows,
    dedup_text,
    drop_already_present,
    existing_hash_counts,
    historical_day_counts,
    load_rules,
    period_deltas,
)


def _db(tmp_path: Path) -> sqlite3.Connection:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    uid = _required_int(c.execute("SELECT id FROM users").fetchone())
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'T-Bank', 'card', 'RUB', 1)",
        (uid,),
    )
    c.commit()
    return c


def _uid(c: sqlite3.Connection) -> int:
    return _required_int(c.execute("SELECT id FROM users").fetchone())


def _required_int(row: sqlite3.Row | None) -> int:
    assert row is not None
    value = row[0]
    assert isinstance(value, int)
    return value


def _inserted_id(cursor: sqlite3.Cursor) -> int:
    value = cursor.lastrowid
    assert value is not None
    return value


def _seed_categories(c: sqlite3.Connection) -> None:
    uid = _uid(c)
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id)"
        " VALUES (?, 'Inc', 1, (SELECT id FROM category_group_types WHERE type='income'))",
        (uid,),
    )
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id)"
        " VALUES (?, 'Exp', 2, (SELECT id FROM category_group_types WHERE type='expense'))",
        (uid,),
    )
    inc = _required_int(c.execute("SELECT id FROM category_groups WHERE name='Inc'").fetchone())
    exp = _required_int(c.execute("SELECT id FROM category_groups WHERE name='Exp'").fetchone())
    cat_sql = "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, ?, ?, ?)"
    c.execute(cat_sql, (inc, "Salary", "salary|wage", 1))
    c.execute(cat_sql, (exp, "Food", "lenta|okey", 2))

    c.execute(cat_sql, (exp, "Misc", "", 3))
    c.commit()


def test_load_rules_splits_income_expense(tmp_path: Path) -> None:
    c = _db(tmp_path)
    _seed_categories(c)
    rules = load_rules(c)
    assert [r["name"] for r in rules["IN"]] == ["Salary"]
    assert rules["IN"][0]["keywords"] == ["salary", "wage"]
    assert [r["name"] for r in rules["OUT"]] == ["Food"]


def test_categorize_rows_assigns_by_sign_and_keyword() -> None:
    rules: dict[str, list[CategoryRule]] = {
        "IN": [CategoryRule(category_id=5, name="Salary", keywords=["salary"])],
        "OUT": [CategoryRule(category_id=9, name="Food", keywords=["lenta"])],
    }
    rows = [
        _row("2026-01-01", 100000, "Salary June"),
        _row("2026-01-01", -5000, "LENTA store"),
        _row("2026-01-01", -100, "unknown"),
    ]
    result = categorize_rows(rows, rules)
    assert result is rows
    assert [row.category_id for row in rows] == [5, 9, None]


def _row(
    date: str,
    amount: int,
    desc: str = "x",
    *,
    tags: tuple[str, str] = ("", ""),
    category_id: int | None = None,
) -> SyncRow:
    bank_category, mcc = tags
    return SyncRow(date, amount, desc, bank_category, mcc, "", category_id=category_id)


def test_existing_hash_counts_is_account_scoped(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct1 = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    acct2 = _inserted_id(c.execute("INSERT INTO accounts (name) VALUES ('Second')"))
    commit_rows(c, acct1, [_row("2026-01-01T00:00:00", -100, "A")], source=TransactionSource.IMPORT)
    c.commit()
    assert len(existing_hash_counts(c, acct1)) == 1
    assert existing_hash_counts(c, acct2) == {}


def test_commit_rows_inserts_with_fields_and_defaults(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    bid = c.execute(
        "INSERT INTO import_batches (account_id, source, created_at) VALUES (?, 'sync', 't')",
        (acct,),
    ).lastrowid
    rows = [
        _row(
            "2026-01-01T00:00:00",
            -100,
            "A",
            tags=("Cafe", "5814"),
            category_id=None,
        ),
        _row("2026-01-02T00:00:00", -200, "B"),
    ]
    inserted, skipped = commit_rows(c, acct, rows, source=TransactionSource.SYNC, batch_id=bid)
    c.commit()
    assert (inserted, skipped) == (2, 0)
    got = c.execute(
        "SELECT amount, description, bank_category, mcc, source, batch_id, account_id"
        " FROM transactions ORDER BY id",
    ).fetchall()
    assert got[0]["bank_category"] == "Cafe"
    assert got[0]["mcc"] == "5814"
    assert got[0]["source"] == "sync"
    assert got[0]["batch_id"] == bid
    assert got[0]["account_id"] == acct

    assert got[1]["bank_category"] == ""
    assert got[1]["mcc"] == ""


def test_commit_rows_preserves_values_and_leaves_transaction_to_caller(tmp_path: Path) -> None:
    c = _db(tmp_path)
    _seed_categories(c)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    category = _required_int(c.execute("SELECT id FROM categories WHERE name='Food'").fetchone())
    row = _row("2026-02-03T04:05:06", -1234, "Shop", category_id=category)
    assert commit_rows(c, acct, [row, row], TransactionSource.IMPORT) == (2, 0)
    stored = c.execute("SELECT date, amount, description, category_id FROM transactions").fetchall()
    assert [tuple(r) for r in stored] == [(row.date, row.amount, row.description, category)] * 2
    assert list(existing_hash_counts(c, acct).values()) == [2]
    c.rollback()
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_commit_rows_skips_existing_hashes(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    rows = [_row("2026-01-01T00:00:00", -100, "A")]
    assert commit_rows(c, acct, rows, source=TransactionSource.IMPORT) == (1, 0)
    c.commit()

    assert commit_rows(c, acct, rows, source=TransactionSource.IMPORT) == (0, 1)
    c.commit()
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1


def test_commit_rows_dedup_is_per_account(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct1 = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    acct2 = _inserted_id(c.execute("INSERT INTO accounts (name) VALUES ('Second')"))
    rows = [_row("2026-01-01T00:00:00", -100, "A")]
    commit_rows(c, acct1, rows, source=TransactionSource.IMPORT)
    c.commit()

    assert commit_rows(c, acct2, rows, source=TransactionSource.IMPORT) == (1, 0)


def test_commit_rows_dedup_within_batch(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())

    rows = [_row("2026-01-01T00:00:00", -100, "A")] * 3
    assert commit_rows(c, acct, rows, source=TransactionSource.IMPORT) == (3, 0)


def test_commit_rows_partial_skip_against_existing(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    row = _row("2026-01-01T00:00:00", -100, "A")
    commit_rows(c, acct, [row], source=TransactionSource.IMPORT)
    c.commit()

    assert commit_rows(c, acct, [row, row, row], source=TransactionSource.IMPORT) == (2, 1)


def test_snapshot_full_shape(tmp_path: Path) -> None:
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id)"
        " VALUES (?, 'Bills', 1, (SELECT id FROM category_group_types WHERE type='expense'))",
        (_uid(c),),
    )
    gid = _required_int(c.execute("SELECT id FROM category_groups").fetchone())
    c.execute(
        "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, 'Rent', 'rent', 1)",
        (gid,),
    )
    cid = _required_int(c.execute("SELECT id FROM categories").fetchone())
    c.execute(
        "INSERT INTO transactions"
        " (currency, base_amount, date, amount, description, account_id, hash, source)"
        " VALUES ('RUB', -100, '2026-01-01T00:00:00', -100, 'x', ?, 'h', 'import')",
        (acct,),
    )
    c.execute(
        "INSERT INTO budgets (category_id, year, month, amount) VALUES (?, 2026, 1, 5000)",
        (cid,),
    )
    c.commit()
    snap = snapshot(c, _uid(c))
    assert [a.name for a in snap.accounts] == ["T-Bank"]
    assert [g.name for g in snap.groups] == ["Bills"]
    assert snap.categories[0].name == "Rent"
    assert snap.categories[0].group_id == gid
    assert len(snap.transactions) == 1
    assert snap.transactions[0].account_id == acct
    assert snap.transactions[0].amount == -100
    assert snap.transactions[0].currency == "RUB"
    assert snap.transactions[0].base_amount == -100
    assert snap.transactions[0].account_amount == -100
    budget = snap.budgets[0]
    assert (budget.category_id, budget.year, budget.month, budget.amount) == (cid, 2026, 1, 5000)


def test_snapshot_includes_connections_without_secrets(tmp_path: Path) -> None:
    c = _db(tmp_path)
    c.execute(
        "INSERT INTO bank_connections (user_id, bank, kind, status, credentials_encrypted,"
        " created_at, updated_at) VALUES (?, 'tbank', 'playwright', 'connected', ?, 't1', 't2')",
        (_uid(c), b"cipher"),
    )
    c.commit()
    conns = snapshot(c, _uid(c)).connections
    assert len(conns) == 1
    assert conns[0].bank == "tbank"
    assert conns[0].status == "connected"
    assert conns[0].has_credentials is True
    assert not hasattr(conns[0], "credentials_encrypted")


def test_historical_day_counts_span_accounts_and_skip_manual(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _uid(c)
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'Second', 'card', 'RUB', 2)",
        (uid,),
    )
    account_rows = c.execute("SELECT id FROM accounts ORDER BY id").fetchall()
    first, second = [_required_int(row) for row in account_rows]
    tx_sql = (
        "INSERT INTO transactions"
        " (currency, base_amount, date, amount, description, account_id, hash, source)"
        " VALUES ('RUB', 0, ?, ?, ?, ?, ?, ?)"
    )
    c.execute(tx_sql, ("2026-07-19T14:22:00", -368000, "Kafe Lesnoj", first, "h1", "sync"))
    c.execute(tx_sql, ("2026-07-19T09:05:00", -368000, "Kafe Lesnoj", second, "h2", "sync"))
    c.execute(tx_sql, ("2026-07-19T10:00:00", -32000, "No coins", first, "h3", "manual"))
    c.execute(tx_sql, ("2026-07-18T10:00:00", -50000, "Pyaterochka", first, "h4", "sheets"))
    c.commit()

    counts = historical_day_counts(c, uid)

    assert counts == {
        ("2026-07-19", -368000, "RUB", "kafe lesnoj"): 2,
        ("2026-07-18", -50000, "RUB", "pyaterochka"): 1,
    }


def test_historical_counts_normalize_and_scope_user_and_sources(tmp_path: Path) -> None:
    c = _db(tmp_path)
    uid = _uid(c)
    acct = _required_int(c.execute("SELECT id FROM accounts").fetchone())
    other_uid = _inserted_id(
        c.execute(
            "INSERT INTO users (email, email_canonical, password_hash, created_at)"
            " VALUES ('other@e.co', 'other@e.co', 'h', 't')",
        )
    )
    other_acct = _inserted_id(
        c.execute(
            "INSERT INTO accounts (user_id, name, type, currency, sort)"
            " VALUES (?, 'Other', 'card', 'RUB', 1)",
            (other_uid,),
        )
    )
    sql = (
        "INSERT INTO transactions (currency, date, amount, description, account_id, hash, source)"
        " VALUES ('RUB', ?, ?, ?, ?, ?, ?)"
    )
    c.executemany(
        sql,
        [
            ("2026-01-01T01:00:00", -10, "Shop! A", acct, "h1", "import"),
            ("2026-01-01T02:00:00", -10, "SHOP A", acct, "h2", "import"),
            ("2026-01-01T03:00:00", -10, "Shop A", acct, "h3", "sync"),
            ("2026-01-01T04:00:00", -10, "Shop A", other_acct, "h4", "import"),
        ],
    )
    assert historical_day_counts(c, uid, (TransactionSource.IMPORT,)) == {
        ("2026-01-01", -10, "RUB", "shop a"): 2,
    }
    assert historical_day_counts(c, uid, ()) == {}


def test_dedup_text_separates_punctuation_and_preserves_unicode_digits() -> None:
    assert dedup_text("  CAFÉ--42\tB  ") == "café 42 b"
    assert dedup_text("") == ""


def test_drop_already_present_is_count_aware() -> None:
    rows = [
        _row("2026-07-19T12:00:00", -368000, "Kafe Lesnoj"),
        _row("2026-07-19T18:00:00", -368000, "Kafe Lesnoj"),
        _row("2026-07-19T18:00:00", -100, "New"),
    ]
    kept, dropped = drop_already_present(rows, {("2026-07-19", -368000, "RUB", "kafe lesnoj"): 1})

    assert dropped == 1
    assert [row.description for row in kept] == ["Kafe Lesnoj", "New"]


def test_dedup_survives_the_bank_rewording_its_own_description(tmp_path: Path) -> None:
    """
    The exact prod duplicate: one pull delivered "...organizations. YandexBank...".

    the next pull the same operation without the dot. One character of drift.
    must not read as a new operation — even when the original leg has since
    been merged into a transfer (its source stays 'sync').
    """
    c = _db(tmp_path)
    uid = _uid(c)
    posted = "Operation in another bank. YandexBank_C2A g. Moskva RUS"
    reworded = "Operation in another bank YandexBank_C2A g. Moskva RUS"
    c.execute(
        "INSERT INTO transactions"
        " (currency, base_amount, date, amount, description, account_id, hash, source, transfer_id)"
        " VALUES ('RUB', -284300, '2026-07-24T12:38:48', -284300, ?, 1, 'h1', 'sync', 'tr1')",
        (posted,),
    )
    c.commit()

    rows = [
        _row("2026-07-24T12:38:48", -284300, reworded),
        _row("2026-07-24T12:13:27", -136300, "Dodo Pizza"),
    ]
    kept, dropped = drop_already_present(rows, historical_day_counts(c, uid))
    assert dropped == 1
    assert [row.description for row in kept] == ["Dodo Pizza"]


def test_commit_rows_skips_only_up_to_the_stored_copy_count(tmp_path: Path) -> None:
    """
    A batch carrying more copies than the ledger skips the surplus.

    This pins the batch-side duplicate bookkeeping: two commits of the same
    row are both accepted, but a third re-commit may only re-insert the
    surplus beyond what the ledger already holds.
    """
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    row = _row("2026-03-01T00:00:00", -100, "A")

    assert commit_rows(c, acct, [row, row], TransactionSource.IMPORT) == (2, 0)
    c.commit()
    assert commit_rows(c, acct, [row, row, row], TransactionSource.IMPORT) == (1, 2)
    c.commit()
    total = c.execute("SELECT COUNT(*) FROM transactions").fetchone()
    assert total is not None
    assert total[0] == 3


def test_drop_already_present_counts_every_batch_copy_against_the_ledger() -> None:
    rows = [_row("2026-03-02T00:00:00", -50, "Coffee")] * 3
    kept, dropped = drop_already_present(
        rows,
        {("2026-03-02", -50, "RUB", "coffee"): 2},
    )
    assert (len(kept), dropped) == (1, 2)


def test_commit_rows_dedupes_against_hashes_written_by_other_write_paths(tmp_path: Path) -> None:
    """
    The dedupe hash must agree with the tx_hash() every other writer uses.

    Statements are imported through import.py and manual rows through the
    routers; each writes tx_hash(account_id, ...). A bank sync of the same
    operation must be recognized as a duplicate instead of double-charging.
    """
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    c.execute(
        INSERT_SQL,
        (
            "2026-03-05T00:00:00",
            -100,
            "RUB",
            -100,
            "A",
            "",
            "",
            None,
            acct,
            None,
            tx_hash(acct, "2026-03-05T00:00:00", -100, "A"),
            "manual",
            None,
            "",
            "",
            None,
            None,
        ),
    )
    c.commit()
    row = _row("2026-03-05T00:00:00", -100, "A")
    assert commit_rows(c, acct, [row], TransactionSource.IMPORT) == (0, 1)


def _error_label(error: Exception) -> str:
    """Recover the ``SQL column '<label>'`` name from a coercion failure."""
    match = re.search(r"SQL column '([^']*)'", str(error))
    assert match is not None
    return match.group(1)


def _seed_ledger(c: sqlite3.Connection, account_id: int) -> None:
    """Add one import-sourced transaction, bypassing connector validation."""
    c.execute(
        "INSERT INTO transactions"
        " (currency, date, amount, description, account_id, hash, source)"
        " VALUES ('RUB', '2026-01-01T00:00:00', -100, 'Shop', ?, 'h1', 'import')",
        (account_id,),
    )
    c.commit()


def test_load_rules_names_the_group_kind_column_when_it_is_not_text(tmp_path: Path) -> None:
    """
    ``load_rules`` must name whichever group-kind column it refuses.

    The income/expense split rests on ``type`` surviving the coercion helper as
    text. Writing a blob there proves the guard fires and names the exact column
    that broke, rather than failing anonymously or mislabelled.
    """
    c = _db(tmp_path)
    _seed_categories(c)
    c.execute("UPDATE category_group_types SET type = x'696e636f6d65' WHERE type = 'income'")
    c.commit()

    with pytest.raises(RowTypeError) as excinfo:
        load_rules(c)

    assert _error_label(excinfo.value) == "kind"


def test_load_rules_names_each_text_category_column_separately(tmp_path: Path) -> None:
    """
    ``load_rules`` must keep distinct labels for ``name`` and ``keywords``.

    Each column flows through its own coercion helper. If the two shared a
    label, or either dropped it, two genuinely different corrupt columns would
    collapse into one indistinguishable error and a mislabelled guard would go
    unnoticed.
    """
    cases = {
        "name": "UPDATE categories SET name = x'414243' WHERE sort = 1",
        "keywords": "UPDATE categories SET keywords = x'414243' WHERE sort = 1",
    }
    for expected_label, corrupt in cases.items():
        c = _db(tmp_path / expected_label)
        _seed_categories(c)
        c.execute(corrupt)
        c.commit()

        with pytest.raises(RowTypeError) as excinfo:
            load_rules(c)

        assert _error_label(excinfo.value) == expected_label


def test_existing_hash_counts_names_a_corrupt_hash_column(tmp_path: Path) -> None:
    """
    A blob hash must be reported as the ``hash`` column it broke.

    ``existing_hash_counts`` builds the per-account dedup set by coercing
    ``hash``. That label is the only thing identifying the offending column, so
    dropping or relabelling it must be a visible failure, not an anonymous one.
    """
    c = _db(tmp_path)
    acct = _required_int(c.execute("SELECT MIN(id) FROM accounts").fetchone())
    _seed_ledger(c, acct)
    c.execute("UPDATE transactions SET hash = x'414243'")
    c.commit()

    with pytest.raises(RowTypeError) as excinfo:
        existing_hash_counts(c, acct)

    assert _error_label(excinfo.value) == "hash"


def test_historical_day_counts_names_a_corrupt_text_column(tmp_path: Path) -> None:
    """
    ``historical_day_counts`` must name whichever column it refuses.

    It coerces ``day``, ``description`` and ``amount`` from every historical
    row, each under its own label. Corrupting one column at a time proves the
    labels stay distinct and wired to the right source column.
    """
    cases = {
        "day": "UPDATE transactions SET date = x'323032362d30312d3031'",
        "description": "UPDATE transactions SET description = x'414243'",
        "amount": "UPDATE transactions SET amount = x'313030'",
        "currency": "UPDATE transactions SET currency = x'555344'",
    }
    for expected_label, corrupt in cases.items():
        c = _db(tmp_path / expected_label)
        acct = _required_int(c.execute("SELECT id FROM accounts").fetchone())
        _seed_ledger(c, acct)
        c.execute(corrupt)
        c.commit()

        with pytest.raises(RowTypeError) as excinfo:
            historical_day_counts(c, _uid(c))

        assert _error_label(excinfo.value) == expected_label


def test_foreign_ingestion_pairs_units_and_keeps_dedup_currency_specific(tmp_path: Path) -> None:
    c = _db(tmp_path)
    try:
        account = _required_int(c.execute("SELECT id FROM accounts").fetchone())
        c.execute("UPDATE users SET base_currency='USD'")
        c.execute("UPDATE accounts SET currency='GEL'")
        c.executemany(
            "INSERT INTO exchange_rates (day,code,rub_per_unit,source)"
            " VALUES ('2026-07-01',?,?,'manual')",
            [("USD", 80), ("GEL", 20), ("EUR", 160)],
        )
        inherited = _row("2026-07-01", 100, "Purchase")
        explicit = _row("2026-07-01", 100, "Purchase")
        explicit.currency = " eur "
        assert commit_rows(c, account, [inherited, explicit], TransactionSource.IMPORT) == (2, 0)
        rows = c.execute(
            "SELECT currency,amount,base_amount,hash,import_account_id,import_hash"
            " FROM transactions ORDER BY id"
        ).fetchall()
        gel_hash = tx_hash(account, "2026-07-01", 100, "Purchase", "GEL")
        eur_hash = tx_hash(account, "2026-07-01", 100, "Purchase", "EUR")
        assert [tuple(row) for row in rows] == [
            ("GEL", 100, 25, gel_hash, account, gel_hash),
            ("EUR", 100, 200, eur_hash, account, eur_hash),
        ]
        assert commit_rows(c, account, [inherited, explicit], TransactionSource.IMPORT) == (0, 2)
    finally:
        c.close()


def test_linked_row_cannot_hide_a_distinct_reference_in_a_mixed_feed() -> None:
    connection = MagicMock()
    connection.execute.return_value = [
        {
            "id": 1,
            "account_currency": "RUB",
            "card": "",
            "currency": "RUB",
            "account_id": 1,
            "origin": 1,
            "date": "2024-02-29",
            "amount": -200,
            "description": "Cafe",
            "bank_operation": "tbank:1",
            "n": 1,
        }
    ]
    other = SyncRow("2024-02-29", -200, "Cafe", "", "", "", bank_operation="tbank:2")
    cash = SyncRow("2024-02-29", -500, "Cash", "", "", "")
    result = period_deltas(connection, {1: [other, cash]}, uid=1, cid=1, source_id=1)
    assert result[1].rows == [other, cash]
    other.bank_operation = None
    assert period_deltas(connection, {1: [other, cash]}, uid=1, cid=1, source_id=1)[1].rows == [
        cash
    ]
    other.currency = "USD"
    for destination in (1, 2):
        delta = period_deltas(connection, {destination: [other]}, uid=1, cid=1, source_id=1)
        assert delta[destination].rows == [other]
    other.bank_operation = "tbank:1"
    other.description = "Cafe posted"
    replay = period_deltas(connection, {1: [other, cash]}, uid=1, cid=1, source_id=1)
    assert replay[1].rows == [cash]
    assert replay[1].skipped == 1


def test_empty_window_has_no_occurrences_to_reserve() -> None:
    connection = MagicMock()
    result = period_deltas(connection, {2: []}, uid=1, cid=1, source_id=2)
    assert result[2].rows == []
    assert result[2].skipped == 0
    connection.execute.assert_not_called()
