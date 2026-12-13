# Copyright (c) 2026
"""
Pins the ingest rule builder against mutants that rename, relabel or rewrite it.

The builder is the only place where the database is turned into income/expense
keyword rules, and it does so column by column through the coercion helpers.
Mutation testing survived every change to those column keys and to the two
queries that feed them, because no test reached past the happy path: the helper
labels, the result column names and the ordering the rule list depends on. Each
test below forces the behavior one surviving mutant family would change.
"""

import sqlite3
from pathlib import Path

import pytest

import monori.server.app.db as dbmod
from monori.server.app.connectors.base import SyncRow
from monori.server.app.db_records import RowTypeError
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import (
    CategoryDefinition,
    build_rules,
    categorize,
    tx_hash,
)
from monori.server.app.ingest import (
    categorize_rows,
    dedup_text,
    existing_hash_counts,
    historical_day_counts,
    load_rules,
)

LABEL_MARK = "SQL column "
ORDER_SQL = "SELECT id, name, keywords, group_id FROM categories ORDER BY sort"
GROUP_SQL = (
    "SELECT g.id, t.type FROM category_groups g JOIN category_group_types t ON t.id=g.type_id"
)
BLOB_STATEMENTS = (
    ("name", "UPDATE categories SET name = x'414243'"),
    ("keywords", "UPDATE categories SET keywords = x'414243'"),
)
BLOB_LABELS = ("name", "keywords")

COUNT_FN = "count"


class _FloatCount:
    """
    Aggregate that hands back a float where a healthy ``COUNT(*)`` gives an int.

    The override is registered under the SQL name ``count`` (``COUNT_FN``); any
    other spelling leaves the production ``COUNT(*)`` untouched and the whole
    probe silently stops testing anything.

    SQLite only consults a user-defined aggregate named ``count`` once it has
    thrown away the plan it cached for the statement, so the caller runs ANALYZE
    after arming it. The production query then sees a count of the wrong shape
    and its coercion helper refuses, naming whichever column label it was written
    with -- which is the one place a relabelled or dropped label becomes visible.
    """

    def __init__(self) -> None:
        """
        Start the tally at nothing.
        """
        self.total = 0

    def step(self, *_values: float | str | bytes | None) -> None:
        """
        Count one more row no matter what the row held.
        """
        self.total += 1

    def finalize(self) -> float:
        """
        Report the tally as a float, the type COUNT(*) never returns.
        """
        return float(self.total)


def _arm_float_count(c: sqlite3.Connection) -> None:
    """
    Swap COUNT(*) for the float-returning aggregate and drop the cached plans.

    The plan cache is the reason a bare registration is invisible to a statement
    that was already run on this connection; ANALYZE rebuilds those plans so the
    override takes effect for the production queries that follow.
    """
    c.create_aggregate(COUNT_FN, -1, _FloatCount)
    c.execute("ANALYZE")


def _db(tmp_path: Path) -> sqlite3.Connection:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 'now')",
    )
    c.commit()
    return c


def _uid(c: sqlite3.Connection) -> int:
    row = c.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
    assert row is not None
    return int(row[0])


def _acct(c: sqlite3.Connection, user_id: int, name: str) -> int:
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, ?, 'card', 'RUB', 7)",
        (user_id, name),
    )
    c.commit()
    row = c.execute("SELECT id FROM accounts WHERE name=?", (name,)).fetchone()
    assert row is not None
    return int(row[0])


def _seed(c: sqlite3.Connection, rows: list[tuple[str, str, str, int]]) -> None:
    uid = _uid(c)
    for group, kind, keywords, sort in rows:
        c.execute(
            "INSERT INTO category_groups (user_id, name, sort, type_id)"
            " VALUES (?, ?, ?, (SELECT id FROM category_group_types WHERE type=?))",
            (uid, group, sort, kind),
        )
        grows = c.execute("SELECT id FROM category_groups WHERE name=?", (group,)).fetchone()
        assert grows is not None
        c.execute(
            "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, ?, ?, ?)",
            (int(grows[0]), group.lower() + "_cat", keywords, sort),
        )
    c.commit()


def _cat_id(c: sqlite3.Connection, name: str) -> int:
    row = c.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()
    assert row is not None
    return int(row[0])


def _first_name(c: sqlite3.Connection, offset: int) -> str:
    row = c.execute(ORDER_SQL + " LIMIT 1 OFFSET ?", (offset,)).fetchone()
    assert row is not None
    return str(row[1])


def _labels(c: sqlite3.Connection) -> list[str]:
    found: list[str] = []
    for column, statement in BLOB_STATEMENTS:
        c.execute("BEGIN")
        c.execute(statement)
        try:
            load_rules(c)
        except RowTypeError as error:
            text = str(error)
            assert LABEL_MARK in text
            found.append(column if "'" + column + "'" in text else "?")
        finally:
            c.rollback()
    return found


NIGHT_ROWS: tuple[tuple[str, int, str, str], ...] = (
    ("2026-01-05T01:00:00", -500, "Night one", "import"),
    ("2026-01-05T23:00:00", -700, "Night two", "import"),
)
SOURCE_ROWS: tuple[tuple[str, int, str, str], ...] = (
    ("2026-02-01T09:00:00", -100, "Sheet row", "workbook"),
    ("2026-02-02T09:00:00", -200, "Bank row", "sync"),
    ("2026-02-03T09:00:00", -300, "Typed row", "manual"),
)


def _row(description: str, amount: int) -> SyncRow:
    return SyncRow(
        date="2026-01-01T00:00:00",
        amount=amount,
        description=description,
        bank_category="",
        mcc="",
        card="",
    )


def _seed_tx(
    c: sqlite3.Connection,
    account_id: int,
    row: tuple[str, int, str, str],
) -> None:
    """
    Store one ledger row with the hash the ingest pipeline would give it.
    """
    date, amount, description, source = row
    c.execute(
        "INSERT INTO transactions (date, amount, description, account_id, hash, source)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            date,
            amount,
            description,
            account_id,
            tx_hash(account_id, date, amount, description),
            source,
        ),
    )
    c.commit()


def test_rule_order_and_day_bounds_rely_on_their_own_clauses(tmp_path: Path) -> None:
    """
    The builder orders categories and the day key truncates the timestamp.

    Two categories deliberately share a sort value while a third sorts before
    them, so the rule list can only come out in the order the statement asked
    for, and two operations on the same day twelve hours apart share one day key
    while their descriptions keep them apart, which only holds while the
    timestamp is cut at the day boundary and the grouping keeps that cut column.
    """
    c = _db(tmp_path / "clauses")
    uid = _uid(c)
    _seed(c, [("Exp", "expense", "beta", 1)])
    group = c.execute("SELECT id FROM category_groups WHERE name='Exp'").fetchone()
    assert group is not None
    for name, keywords, sort in (("First", "alpha", 2), ("Third", "gamma", 2)):
        c.execute(
            "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, ?, ?, ?)",
            (int(group[0]), name, keywords, sort),
        )
    account = _acct(c, uid, "Card")
    for row in NIGHT_ROWS:
        _seed_tx(c, account, row)
    c.commit()

    rules = load_rules(c)
    counts = historical_day_counts(c, uid)

    assert [rule.name for rule in rules["OUT"]] == ["exp_cat", "First", "Third"]
    assert {day for day, _, _ in counts} == {"2026-01-05"}
    assert len(counts) == 2


def test_historical_day_counts_honour_the_source_arguments(tmp_path: Path) -> None:
    """
    Which sources count as history is an argument, not a fixed list.

    Each row only arrives when the reading names its own source, and the default
    reading leaves the manually typed row out altogether, so the filter and the
    argument feeding it both stay observable.
    """
    c = _db(tmp_path / "sources")
    uid = _uid(c)
    account = _acct(c, uid, "Card")
    for row in SOURCE_ROWS:
        _seed_tx(c, account, row)

    default = historical_day_counts(c, uid)
    only_sync = historical_day_counts(c, uid, (TransactionSource.SYNC,))
    only_manual = historical_day_counts(c, uid, (TransactionSource.MANUAL,))

    assert sorted(key[2] for key in default) == ["bank row", "sheet row"]
    assert [key[2] for key in only_sync] == ["bank row"]
    assert [key[2] for key in only_manual] == ["typed row"]


def test_load_rules_reads_every_column_by_its_own_name(tmp_path: Path) -> None:
    """
    Each coercion in the builder must name the column it reads.

    A blob in keywords or in name proves which helper looked at which column, so
    relabelled, duplicated or dropped keys turn into a refusal naming a different
    column. The group key cannot be corrupted in place at all, because the schema
    guards that reference, which is why its label is pinned by mock instead.
    """
    c = _db(tmp_path / "labels")
    _seed(c, [("Exp", "expense", "cafe", 1)])

    assert _labels(c) == list(BLOB_LABELS)


def test_load_rules_reads_the_group_kind_from_its_alias(tmp_path: Path) -> None:
    """
    The group kind is read from the aliased result column, not from type.

    The query renames type to kind, so only that alias reaches the coercion
    helper, and a broken kind must be reported under its own name.
    """
    c = _db(tmp_path / "alias")
    _seed(c, [("Inc", "income", "salary", 1)])
    c.execute("UPDATE category_group_types SET type = x'696e636f6d65' WHERE type='income'")
    c.commit()

    with pytest.raises(RowTypeError) as excinfo:
        load_rules(c)

    assert "SQL column 'kind'" in str(excinfo.value)


def test_load_rules_lists_rules_in_the_queried_category_order(tmp_path: Path) -> None:
    """
    Rule order follows the sort column the builder asks the database for.

    Rules are appended while iterating the categories query, so that ordering is
    the only thing deciding which of two categories sharing a keyword wins.
    """
    c = _db(tmp_path / "order")
    _seed(
        c,
        [
            ("Second", "expense", "cafe", 5),
            ("First", "expense", "cafe", 1),
        ],
    )
    rows = [_row("CAFE corner", -100)]

    rules = load_rules(c)
    categorized = categorize_rows(rows, rules)

    assert [r.name for r in rules["OUT"]] == [_first_name(c, 0), _first_name(c, 1)]
    assert categorized[0].category_id == _cat_id(c, _first_name(c, 0))


def test_load_rules_keeps_the_group_join_that_supplies_the_kind(tmp_path: Path) -> None:
    """
    Group kinds arrive through the type join, so the join is what builds rules.

    Without the join every category lacks a kind and therefore lacks a rule; the
    builder must produce the keyword rules that the join makes possible.
    """
    c = _db(tmp_path / "join")
    _seed(c, [("Inc", "income", "salary|wage", 1), ("Exp", "expense", "cafe", 2)])

    rules = load_rules(c)

    assert [r.name for r in rules["IN"]] == ["inc_cat"]
    assert [r.keywords for r in rules["IN"]] == [["salary", "wage"]]
    assert [r.name for r in rules["OUT"]] == ["exp_cat"]
    assert rules["IN"][0].category_id == _cat_id(c, "inc_cat")
    assert rules["OUT"][0].category_id == _cat_id(c, "exp_cat")


def test_load_rules_matches_the_rule_assembler_column_for_column(
    tmp_path: Path,
) -> None:
    """
    The builder and the rule assembler agree on what a category becomes.

    Feeding the same rows through both paths keeps the column mapping honest:
    keywordless categories and kindless groups must stay out of both.
    """
    c = _db(tmp_path / "parity")
    _seed(c, [("Exp", "expense", "cafe", 1), ("Inc", "income", "", 2)])

    from_builder = load_rules(c)
    categories = [
        CategoryDefinition(
            id=int(row[0]),
            name=str(row[1]),
            keywords=None if row[2] == "" else str(row[2]),
            group_id=int(row[3]),
        )
        for row in c.execute(ORDER_SQL)
    ]
    groups = {int(row[0]): str(row[1]) for row in c.execute(GROUP_SQL)}
    direct = build_rules(categories, groups)

    assert from_builder == direct
    assert sum(len(v) for v in direct.values()) == 1
    assert direct["IN"] == []


def test_load_rules_rules_route_money_by_direction(tmp_path: Path) -> None:
    """
    The rules the builder returns really do split income from expense.

    A positive amount matching an expense keyword is a refund and belongs to the
    expense side, which only the kind read from the group type can express.
    """
    c = _db(tmp_path / "categorize")
    _seed(c, [("Inc", "income", "salary", 1), ("Exp", "expense", "cafe", 2)])
    rules = load_rules(c)

    assert categorize("salary transfer in", 500, rules) == _cat_id(c, "inc_cat")
    assert categorize("cafe lunch", -500, rules) == _cat_id(c, "exp_cat")
    assert categorize("cafe refund", 500, rules) == _cat_id(c, "exp_cat")
    assert categorize("salary", -500, rules) is None
    assert categorize("", -500, rules) is None


def test_existing_hash_counts_scopes_counts_per_account(tmp_path: Path) -> None:
    """
    The dedup map holds the hashes of one account and nothing else.

    Two accounts carry the identical operation and one of them holds a second
    copy, so both the account filter and the aggregate are observable.
    """
    c = _db(tmp_path / "hashes")
    uid = _uid(c)
    first = _acct(c, uid, "First")
    second = _acct(c, uid, "Second")
    _seed_tx(c, first, ("2026-01-02T00:00:00", -100, "Shop", "import"))
    _seed_tx(c, second, ("2026-01-02T00:00:00", -100, "Shop", "import"))
    _seed_tx(c, first, ("2026-01-02T00:00:00", -100, "Shop", "sync"))

    first_counts = existing_hash_counts(c, first)
    second_counts = existing_hash_counts(c, second)

    assert len(first_counts) == 1
    assert len(second_counts) == 1
    assert list(first_counts.values()) == [2]
    assert list(second_counts.values()) == [1]
    assert set(first_counts) != set(second_counts)


def test_historical_day_counts_fuses_filter_join_and_grouping(
    tmp_path: Path,
) -> None:
    """
    Day counts span the user's accounts but only statement-shaped sources.

    The same operation on a second account of the same user collides into one
    day key, while a manual row and a stranger's identical row stay out, which
    only the source filter, the user join and the grouping together produce.
    """
    c = _db(tmp_path / "hist")
    uid = _uid(c)
    mine = _acct(c, uid, "Mine")
    also_mine = _acct(c, uid, "AlsoMine")
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('o@e.co', 'o@e.co', 'h', 'now')",
    )
    c.commit()
    other = c.execute("SELECT id FROM users WHERE email='o@e.co'").fetchone()
    assert other is not None
    theirs = _acct(c, int(other[0]), "Theirs")

    _seed_tx(c, mine, ("2026-01-05T09:00:00", -500, "Cafe One", "workbook"))
    _seed_tx(c, also_mine, ("2026-01-05T21:00:00", -500, "CAFE, one!", "sync"))
    _seed_tx(c, mine, ("2026-01-06T09:00:00", -700, "Lunch cash", "manual"))
    _seed_tx(c, mine, ("2026-01-07T09:00:00", -900, "Foreign feed", "import"))
    _seed_tx(c, theirs, ("2026-01-07T09:00:00", -900, "Foreign feed", "import"))

    counts = historical_day_counts(c, uid)

    assert counts == {
        ("2026-01-05", -500, "cafe one"): 2,
        ("2026-01-07", -900, "foreign feed"): 1,
    }
    assert historical_day_counts(c, int(other[0])) == {("2026-01-07", -900, "foreign feed"): 1}
    assert dedup_text("  CAFE, one! ") == "cafe one"
    assert dedup_text(None) == ""


def _blame(error: RowTypeError) -> str:
    """
    Read the column name a coercion helper blamed, exactly as it wrote it.

    A dropped label prints bare and a relabelled one prints the substitute, so
    the caller compares against the quoted healthy form to tell the code under
    test apart from one whose label no longer names its own column.
    """
    return str(error)[len(LABEL_MARK) : str(error).index(" must be ")]


COUNT_TRAP_ROWS: tuple[tuple[str, int, str, str], ...] = (
    ("2026-01-05T01:00:00", -500, "Cafe", "import"),
    ("2026-01-05T02:00:00", -500, "Cafe", "import"),
)


def test_hash_count_refuses_a_floating_count_under_its_own_alias(
    tmp_path: Path,
) -> None:
    """
    A float where COUNT(*) belongs aborts naming the count by its own alias.

    The dedup map counts rows through a helper that must refuse a non-integer,
    and the only value that proves which label the count carries is a count of
    the wrong shape, so an unlabelled or renamed count would blame something
    other than the alias the query gave it.
    """
    c = _db(tmp_path / "hashcount")
    uid = _uid(c)
    account = _acct(c, uid, "Card")
    for row in COUNT_TRAP_ROWS:
        _seed_tx(c, account, row)

    _arm_float_count(c)

    with pytest.raises(RowTypeError) as caught:
        existing_hash_counts(c, account)

    assert _blame(caught.value) == "'n'"


def test_day_count_refuses_a_floating_count_under_its_own_alias(
    tmp_path: Path,
) -> None:
    """
    The per-day tally refuses a floating count naming the same alias.

    Here the count is not a dict value but the increment added to one, so a
    label dropped on the way into that sum would fall back to the generic
    placeholder and the refusal would stop naming the query's own count.
    """
    c = _db(tmp_path / "daycount")
    uid = _uid(c)
    account = _acct(c, uid, "Card")
    for row in COUNT_TRAP_ROWS:
        _seed_tx(c, account, row)

    _arm_float_count(c)

    with pytest.raises(RowTypeError) as caught:
        historical_day_counts(c, uid)

    assert _blame(caught.value) == "'n'"


def test_day_count_refuses_bytes_in_the_amount_by_its_own_name(
    tmp_path: Path,
) -> None:
    """
    Bytes stored in the amount abort the day tally naming that column.

    The amount column has no foreign key, so SQLite keeps a blob the ledger
    never writes, and the coercion helper is the first thing to touch it; the
    name it prints is the only witness that the amount, not a neighbour, broke.
    """
    c = _db(tmp_path / "amountblob")
    uid = _uid(c)
    account = _acct(c, uid, "Card")
    _seed_tx(c, account, ("2026-01-05T01:00:00", -500, "Cafe", "import"))
    c.execute("UPDATE transactions SET amount = x'3130'")
    c.commit()

    with pytest.raises(RowTypeError) as caught:
        historical_day_counts(c, uid)

    assert _blame(caught.value) == "'amount'"


def test_load_rules_refuses_a_fractional_group_by_its_own_name(
    tmp_path: Path,
) -> None:
    """
    A group id stored as a fraction aborts the builder naming that column.

    The category rows carry their group as a plain integer column with no key
    behind it, so a stored fraction survives to the helper that reads it, and
    the label it prints separates the column that broke from the id read first.
    """
    c = _db(tmp_path / "groupfrac")
    uid = _uid(c)
    c.execute(
        "INSERT INTO category_groups (user_id, name, sort, type_id)"
        " VALUES (?, 'Inc', 1, (SELECT id FROM category_group_types WHERE type='income'))",
        (uid,),
    )
    c.commit()
    group = c.execute("SELECT id FROM category_groups WHERE name='Inc'").fetchone()
    assert group is not None
    c.execute(
        "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, 'Salary', 'salary', 1)",
        (int(group[0]),),
    )
    c.commit()
    c.execute("PRAGMA foreign_keys=OFF")
    c.execute("UPDATE categories SET group_id = '5.5'")
    c.commit()

    with pytest.raises(RowTypeError) as caught:
        load_rules(c)

    assert _blame(caught.value) == "'group_id'"
