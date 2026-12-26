# Copyright (c) 2026
"""
Pins the workbook catalog writers and the guards that resolve a sheet row.

Apply reads its catalog column by column through the coercion helpers and then
resolves every sheet row either through the grouped lookup, when the sheet wrote
a group, or through the name-only fallback, when that cell stayed empty. Mutation
testing kept survivors on both halves: the column keys the readers look up, the
sort arithmetic that places a fresh row, a guard rewritten so a written group
always counted as absent, and the policy default mangled into another string.
Each test below forces one of those behaviors, so a changed column key, guard or
default fails loudly instead of quietly resolving sheet rows onto the wrong
category or ordering a new catalog row against nothing.
"""

import dataclasses
import pathlib
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import cast

import pytest

import monori.server.app.db as dbmod
import monori.server.app.workbook.apply as applymod
from monori.server.app.db_records import RowTypeError
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.workbook.apply import WorkbookApplyResult
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookBudget,
    WorkbookCategory,
    WorkbookGroup,
    WorkbookTransaction,
)

_LABEL_RE = re.compile("SQL column '([^']*)'")
_NUMERIC = 7
_NUMERIC_NAMES = frozenset({"id", "group_id", "s", "year", "month", "transaction_sign"})
_ANSWER_NAMES = {
    "index": ("name", "id", "transaction_sign"),
    "groups": ("id", "name"),
    "upsert": ("id", "group_id", "name"),
    "max": ("group_id", "s"),
    "conflicts": ("name", "year", "month"),
}
_TEXT_NAMES = frozenset({"name", "kind", "keywords", "day", "description", "hash"})
_STATEMENTS = {
    "index": "SELECT c.id, c.name, t.transaction_sign FROM categories c",
    "groups": "SELECT id, name FROM category_groups",
    "upsert": "SELECT c.id, c.group_id, c.name FROM categories c",
    "max": "SELECT c.group_id, MAX(c.sort) s FROM categories c",
    "conflicts": "SELECT cat.name AS name, b.year AS year, b.month AS month FROM budgets b",
}


_Cell = int | str | float | bytes | None
_Row = Mapping[str, object]
_Args = tuple[object, ...]
_Label = str
_Reader = Callable[..., object]

_NEW_CATEGORY = [WorkbookCategory(group="Alpha", name="Transfers", group_kind="expense")]
_GROUP_IDS = {"Alpha": 1}
_EMPTY_ROW: _Row = {}


_READER_NAMES = ("_category_index", "_upsert_groups", "_upsert_categories")


def _reader(name: str) -> _Reader:
    """
    Hand back one catalog reader without reaching into the module by attribute.

    The grouped readers stay private because the router only ever calls
    ``apply_workbook``, while the column probes below have to reach each of them
    on its own, so they are looked up by their literal names.
    """
    readers = {label: getattr(applymod, label) for label in (*_READER_NAMES, "budget_conflicts")}
    assert name in readers
    found = readers[name]
    assert callable(found)
    return cast("_Reader", found)


def _label(error: Exception) -> str:
    """
    Read the column name out of a refusal raised by a coercion helper.
    """
    match = _LABEL_RE.search(str(error))
    assert match is not None
    return match.group(1)


class _Rows:
    """
    Hand the rows of one statement to the reader that asked for them.
    """

    def __init__(self, rows: list[_Row]) -> None:
        """
        Remember the answer prepared for one statement.
        """
        self._rows = rows

    def __iter__(self) -> Iterator[_Row]:
        """
        Yield the prepared rows in the order the statement returned them.
        """
        return iter(self._rows)


class _Spy:
    """
    Answer each catalog statement with a row built for that reader alone.

    A reader that stopped asking for its catalog by name would be answered by no
    entry at all, which is what the statement assertions below rely on.
    """

    def __init__(self) -> None:
        """
        Start with no prepared answers and no statements seen.
        """
        self.answers: dict[str, list[_Row]] = {}
        self.asked: list[str] = []

    def execute(
        self,
        sql: str,
        params: Sequence[_Cell] | Mapping[str, _Cell] = (),
    ) -> _Rows:
        """
        Answer the statement the probe prepared an answer for.
        """
        del params
        self.asked.append(sql)
        for key, statement in _STATEMENTS.items():
            if sql.startswith(statement):
                return _Rows(self.answers.get(key, []))
        msg = "reader issued a statement no probe prepared: " + sql
        raise AssertionError(msg)

    def asked_for(self, key: str) -> bool:
        """
        Report whether the reader really issued the statement of one probe.
        """
        return any(sql.startswith(_STATEMENTS[key]) for sql in self.asked)


def _healthy(key: str, **overrides: _Cell) -> _Row:
    """
    Build the answer a healthy catalog row gives to one reader's statement.

    Text columns answer as text and numeric columns as numbers, exactly as the
    driver would answer them, so a caller can overwrite a single column with a
    value of the other type and be certain nothing else in the row changed.
    """
    values = {name: _NUMERIC if name in _NUMERIC_NAMES else "text" for name in _ANSWER_NAMES[key]}
    values.update(overrides)
    return values


def _broken(key: str, column: str) -> _Row:
    """
    Hand back the row a mangled statement would produce for one column.

    The column keeps its own name but answers with the other type, which is what
    a rewritten result expression does to a catalog row: the reader still finds
    the column and then has to decide what to do with a value it cannot use.
    """
    return _healthy(key, **{column: "text" if column in _NUMERIC_NAMES else _NUMERIC})


def _outcome(key: str, reader: _Reader, args: _Args, row: _Row) -> str:
    """
    Report what a reader does with one malformed column, verbatim.

    The column either aborts the read, in which case the refusal names it, or the
    reader works with the row regardless, in which case the answer it hands back
    is the evidence. Both shapes come back as text so one assertion covers both.

    The caller passes the prepared row, because which column a reader touches
    first depends on the order its own statement lists them in.
    """
    spy = _Spy()
    spy.answers = {
        key: [row],
        "upsert": [_healthy("upsert")] if key != "upsert" else [row, _EMPTY_ROW],
        "max": [_healthy("max")],
    }
    try:
        return repr(reader(spy, *args))
    except RowTypeError as error:
        return _label(error)
    except KeyError as error:
        return "missing:" + str(error)


def test_index_validates_name_before_reaching_for_the_id() -> None:
    """
    The index keys itself by category name and carries the id of the same row.

    A name the reader cannot use still produces its entry under the value the
    read fell back to, while an id of the wrong shape aborts the read naming its
    own column, so the two lookups stay separate and neither one can be dropped.
    """
    broken_name = _healthy("index", id=7, name=7)
    healthy_rest = _healthy("index")

    index = _reader("_category_index")
    broken = _outcome("index", index, (1,), broken_name)
    healthy = _outcome("index", index, (1,), healthy_rest)

    assert broken == "name"
    assert healthy == "({'text': [7]}, {7: 7})"


def test_readers_ask_for_the_catalog_their_probes_depend_on() -> None:
    """
    Every catalog reader must really query the catalog its probes rely on.

    The probes only mean anything while each reader asks for its own columns, so
    the statement each one issues is pinned next to the reader that issued it.
    """
    spy = _Spy()
    spy.answers = {key: [_healthy(key)] for key in _STATEMENTS}

    _reader("_category_index")(spy, 1)
    _reader("_upsert_groups")(spy, 1, [])
    _reader("_upsert_categories")(spy, 1, [], {})
    applymod.budget_conflicts(spy, 1, [])

    for key in _STATEMENTS:
        assert spy.asked_for(key), key
    assert "GROUP BY c.group_id" in " ".join(spy.asked)


@pytest.mark.parametrize(
    ("key", "reader", "args", "column", "outcome"),
    [
        ("groups", _reader("_upsert_groups"), (1, []), "name", "name"),
        ("groups", _reader("_upsert_groups"), (1, []), "id", "id"),
        ("index", _reader("_category_index"), (1,), "name", "name"),
        ("index", _reader("_category_index"), (1,), "id", "id"),
        ("index", _reader("_category_index"), (1,), "transaction_sign", "transaction_sign"),
        (
            "upsert",
            _reader("_upsert_categories"),
            (1, _NEW_CATEGORY, _GROUP_IDS),
            "id",
            "id",
        ),
        (
            "upsert",
            _reader("_upsert_categories"),
            (1, _NEW_CATEGORY, _GROUP_IDS),
            "name",
            "name",
        ),
        (
            "upsert",
            _reader("_upsert_categories"),
            (1, _NEW_CATEGORY, _GROUP_IDS),
            "group_id",
            "group_id",
        ),
        ("conflicts", applymod.budget_conflicts, (1, []), "name", "name"),
        ("conflicts", applymod.budget_conflicts, (1, []), "year", "year"),
        ("conflicts", applymod.budget_conflicts, (1, []), "month", "month"),
    ],
)
def test_every_reader_rejects_the_column_it_validates(
    key: str,
    reader: _Reader,
    args: _Args,
    column: str,
    outcome: str,
) -> None:
    """
    Every catalog column is validated on its own and refused by its own label.

    The readers touch their columns in the order each statement lists them, so
    the label that comes back is the only evidence of which lookup ran: a shared,
    dropped or shifted label would report a different column than the one broken.
    """
    assert _outcome(key, reader, args, _broken(key, column)) == outcome


def test_conflict_probe_keys_a_cell_by_all_three_of_its_columns() -> None:
    """
    A budget cell collides only when name, year and month all line up together.

    With every column shaped as a healthy row shapes them the probe finds the
    cell, and the same probe asked for a different year does not, so none of the
    three columns can be dropped, swapped with a neighbour or left unvalidated.
    """
    cells = [WorkbookBudget(category="Groceries", year=2026, month=3, amount=222)]

    def probe(overrides: Mapping[str, _Cell]) -> int:
        spy = _Spy()
        spy.answers = {"conflicts": [_healthy("conflicts", **overrides)]}
        return applymod.budget_conflicts(spy, 1, cells)

    assert probe({"name": "Groceries", "year": 2026, "month": 3}) == 1
    assert probe({"name": "Groceries", "year": 2027, "month": 3}) == 0


def test_new_group_keeps_the_sort_the_sheet_wrote(tmp_path: pathlib.Path) -> None:
    """
    A stored group is reused untouched while a fresh one takes its own sort.

    The sheet asks for sorts that differ from the stored row, so a renumbering
    pass or a rewritten sort shows up as a changed row, and the generated id of
    the new group still continues the stored sequence instead of restarting it.
    """
    c, uid = _db(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    before = _group_rows(c, uid)

    ids, created = _reader("_upsert_groups")(
        c,
        uid,
        [
            WorkbookGroup(name="Alpha", sort=99, kind="expense"),
            WorkbookGroup(name="Zeta", sort=7, kind="income"),
        ],
    )
    c.commit()

    assert created == 1
    assert ids["Alpha"] == before[0][0]
    assert ids["Zeta"] > before[0][0]
    assert _group_rows(c, uid) == [*before, (ids["Zeta"], "Zeta", 7)]


def test_new_category_starts_above_the_group_and_climbs(tmp_path: pathlib.Path) -> None:
    """
    A stored category keeps its sort and a fresh one continues from that group.

    The group already carries a category sorted at three, so the created row can
    only be placed from the aggregate of that same group, and the category whose
    group is absent from the catalog must not be counted as created.
    """
    c, uid = _db(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    group_ids = {"Alpha": _gid(c, "Alpha")}

    ids, created = _reader("_upsert_categories")(
        c,
        uid,
        [
            WorkbookCategory(group="Alpha", name="Groceries", group_kind="expense"),
            WorkbookCategory(
                group="Alpha",
                name="Transfers",
                keywords="move",
                group_kind="expense",
            ),
            WorkbookCategory(group="Beta", name="Unknown", group_kind="expense"),
        ],
        group_ids,
    )
    c.commit()

    assert created == 1
    assert sorted(ids) == [("alpha", "groceries"), ("alpha", "transfers")]
    assert _category_rows(c, uid) == [(1, "Groceries", 3, ""), (2, "Transfers", 4, "move")]


def test_reused_category_keeps_its_own_row_intact(tmp_path: pathlib.Path) -> None:
    """
    A category the user already owns resolves to that row and is never doubled.

    The stored row keeps the sort and keyword text it carries while the sheet
    asks for different ones, so an insert instead of a reuse would add a twin
    category and shift the order of every row the group holds.
    """
    c, uid = _db(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    stored = _category_rows(c, uid)
    group_ids = {"Alpha": _gid(c, "Alpha")}

    ids, created = _reader("_upsert_categories")(
        c,
        uid,
        [
            WorkbookCategory(
                group="Alpha",
                name="Groceries",
                keywords="canned",
                group_kind="expense",
            ),
        ],
        group_ids,
    )

    assert (created, ids) == (0, {("alpha", "groceries"): stored[0][0]})
    assert _category_rows(c, uid) == stored


def test_transaction_guard_resolves_a_colliding_name_through_its_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    A written group picks the category of that group, never the first name hit.

    The same category name lives in two groups, so the name-only fallback cannot
    decide between them and resolving the row at all proves the grouped lookup
    ran, while the group the sheet named decides which of the two it landed on.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))

    assert _resolve(c, uid, account, _tx("Groceries", "Beta", "Shop Beta row")) == (
        "Beta",
        "Groceries",
    )
    assert _resolve(c, uid, account, _tx("Groceries", "Alpha", "Shop Alpha row")) == (
        "Alpha",
        "Groceries",
    )


def test_transaction_guard_falls_back_only_for_a_written_empty_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    A group cell written as empty still falls back to the unique name match.

    One category carries the name here, so the row whose group cell stayed empty
    must resolve instead of being reported unknown, and the very same row with a
    group the catalog does not carry has to stay unmatched rather than be guessed
    onto the category that does carry the name. The sheet declares the group it
    carries, which is what makes the group it omits a written blank.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    declared = _catalog(
        groups=[WorkbookGroup(name="Alpha", sort=1, kind="expense")],
        categories=[WorkbookCategory(group="Alpha", name="Groceries", group_kind="expense")],
    )

    assert _resolve(c, uid, account, _tx("Groceries", "", "Shop sole row"), declared) == (
        "Alpha",
        "Groceries",
    )
    assert _resolve(c, uid, account, _tx("Groceries", "Gamma", "Shop Gamma row"), declared) == (
        "None",
        "None",
    )


def test_transaction_guard_refuses_an_ambiguous_name_without_a_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    An ambiguous name without a group stays uncategorized rather than guessed.

    The catalog that resolved above now carries the name twice, so the fallback
    has to refuse the row instead of taking the first or the last carrier, while
    a row carrying no category at all stays uncategorized without being reported
    as an unmatched name.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))

    assert _resolve(c, uid, account, _tx("Groceries", "", "Shop both rows")) == (
        "None",
        "None",
    )


def test_transaction_guard_warns_about_unknown_names_and_blank_cells(
    tmp_path: pathlib.Path,
) -> None:
    """
    A name the catalog lacks and a blank category cell produce different notices.

    The unknown group is reported as an unmatched name while the blank row is
    reported as carrying no category, so the two counters cannot be merged,
    dropped or swapped without one of the two notices going missing.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    parsed = _catalog(
        groups=[WorkbookGroup(name="Alpha", sort=1, kind="expense")],
        categories=[WorkbookCategory(group="Alpha", name="Groceries", group_kind="expense")],
        transactions=[
            _tx("Groceries", "Gamma", "Shop Gamma row"),
            _tx("", "", "Shop blank cell"),
        ],
    )

    result = apply_workbook_for(c, uid, parsed, account)

    assert _stamped(c, "Shop Gamma row") == ("None", "None")
    assert _stamped(c, "Shop blank cell") == ("None", "None")
    assert any("match nothing" in warning for warning in result.warnings)
    assert any("carry no category" in warning for warning in result.warnings)


def test_budget_guard_resolves_the_colliding_cell_through_its_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    A budget naming a group lands on that group category and not the other.

    The name is ambiguous by design, so writing the cell at all proves the grouped
    lookup decided, and the sibling category has to stay untouched while a cell
    naming a group the catalog lacks is skipped outright.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))
    alpha = _cid(c, "Alpha")
    beta = _cid(c, "Beta")
    parsed = _catalog(
        budgets=[
            _budget("Groceries", "Beta", 3),
            _budget("Groceries", "Gamma", 4),
        ],
    )

    result = apply_workbook_for(c, uid, parsed, account)

    assert (result.budgets_written, result.budgets_skipped) == (1, 1)
    assert _cell(c, beta, 3) == 222
    assert _cell(c, alpha, 3) is None
    assert _cell(c, beta, 4) is None


def test_budget_guard_falls_back_only_for_a_written_empty_group(
    tmp_path: pathlib.Path,
) -> None:
    """
    Budgets share the two branch resolution the transaction rows already use.

    Two categories carrying the name make an empty group ambiguous and the cell is
    skipped; with a single carrier the very same cell resolves and is written, so
    neither branch can absorb the other and neither condition can be dropped.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))

    ambiguous = apply_workbook_for(
        c,
        uid,
        _catalog(budgets=[_budget("Groceries", "", 4)]),
        account,
    )

    assert (ambiguous.budgets_written, ambiguous.budgets_skipped) == (0, 1)

    _drop_group(c, "Beta")
    sole = _cid(c, "Alpha")
    written = apply_workbook_for(
        c,
        uid,
        _catalog(
            groups=[WorkbookGroup(name="Alpha", sort=1, kind="expense")],
            categories=[WorkbookCategory(group="Alpha", name="Groceries", group_kind="expense")],
            budgets=[_budget("Groceries", "", 5)],
        ),
        account,
    )

    assert (written.budgets_written, written.budgets_skipped) == (1, 0)
    assert _cell(c, sole, 5) == 222


def test_budget_policy_default_overwrites_while_skip_keeps_the_cell(
    tmp_path: pathlib.Path,
) -> None:
    """
    The default policy must behave exactly like overwrite and never like skip.

    The same conflicting cell is written away by the default and left untouched by
    the skip policy, so the default argument cannot be mangled into either of the
    two other policies without one of these two assertions failing.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))
    beta = _cid(c, "Beta")

    default = apply_workbook_for(
        c,
        uid,
        _catalog(budgets=[_budget("Groceries", "Beta", 2)]),
        account,
    )
    after_default = _cell(c, beta, 2)

    c.execute("UPDATE budgets SET amount=111 WHERE category_id=?", (beta,))
    c.commit()
    skipped = apply_workbook_for(
        c,
        uid,
        _catalog(budgets=[_budget("Groceries", "Beta", 2)]),
        account,
        budget_policy="skip",
    )

    assert (default.budgets_written, default.budgets_skipped) == (1, 0)
    assert after_default == 222
    assert (skipped.budgets_written, skipped.budgets_skipped) == (0, 1)
    assert _cell(c, beta, 2) == 111


def test_a_call_that_names_no_policy_uses_the_production_default(
    tmp_path: pathlib.Path,
) -> None:
    """
    Omitting the policy entirely still overwrites a cell that already exists.

    The other policy test hands the policy through a wrapper that re-supplies it,
    so a mangled default in the function signature would hide behind that re-
    supply; here nothing but the signature's own default can pick a behavior, and
    a pre-existing conflicting cell is bumped to the new amount only while that
    default still means overwrite, never while it silently means skip.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))
    beta = _cid(c, "Beta")
    c.execute(
        "INSERT INTO budgets (category_id, year, month, amount) VALUES (?, 2026, 2, 111)",
        (beta,),
    )
    c.commit()

    result = applymod.apply_workbook(
        c,
        uid,
        _catalog(budgets=[_budget("Groceries", "Beta", 2)]),
        {"RUB:": account},
    )
    c.commit()

    assert (result.budgets_written, result.budgets_skipped) == (1, 0)
    assert _cell(c, beta, 2) == 222


def test_import_batch_reports_the_rows_it_inserted_and_dropped(
    tmp_path: pathlib.Path,
) -> None:
    """
    The batch summary reports the insert count of its own account and batch.

    One new row and one row a sync already delivered to another account must
    reach the result exactly as the import counted them, with only the inserted
    row stamped by the batch and the batch row carrying the workbook source.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha", "Beta"))
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'Credit', 'card', 'RUB', 2)",
        (uid,),
    )
    other = c.execute("SELECT id FROM accounts WHERE name='Credit'").fetchone()
    assert other is not None
    c.execute(
        "INSERT INTO transactions"
        " (date, amount, currency, base_amount, description, account_id, hash, source)"
        " VALUES ('2026-01-05T10:00:00', -900, 'RUB', -900, 'Shop already', ?, 'h-sync', 'sync')",
        (int(other[0]),),
    )
    c.commit()
    parsed = _catalog(
        transactions=[
            _tx("Groceries", "Beta", "Shop brand new"),
            _tx("Groceries", "Beta", "Shop already", -900),
        ],
    )

    result = apply_workbook_for(c, uid, parsed, account)

    assert (result.inserted, result.skipped) == (1, 1)
    assert len(result.batches) == 1
    batch = result.batches[0]
    assert (batch.account_id, batch.inserted) == (account, 1)
    stamped = c.execute("SELECT description, batch_id FROM transactions ORDER BY id").fetchall()
    assert [str(row[0]) for row in stamped] == ["Shop already", "Shop brand new"]
    assert stamped[0][1] is None
    assert int(stamped[1][1]) == batch.batch_id
    stored = c.execute("SELECT account_id, source, inserted FROM import_batches").fetchall()
    assert [(int(row[0]), str(row[1]), int(row[2])) for row in stored] == [
        (account, "workbook", 1),
    ]


def _catalog(
    transactions: list[WorkbookTransaction] | None = None,
    budgets: list[WorkbookBudget] | None = None,
    groups: list[WorkbookGroup] | None = None,
    categories: list[WorkbookCategory] | None = None,
) -> ParsedWorkbook:
    return ParsedWorkbook(
        groups=groups
        or [
            WorkbookGroup(name="Alpha", sort=1, kind="expense"),
            WorkbookGroup(name="Beta", sort=2, kind="expense"),
        ],
        categories=categories
        or [
            WorkbookCategory(group="Alpha", name="Groceries", group_kind="expense"),
            WorkbookCategory(group="Beta", name="Groceries", group_kind="expense"),
        ],
        transactions=transactions or [],
        budgets=budgets or [],
        warnings=[],
        errors=[],
    )


def _tx(category: str, group: str, description: str, amount: int = -1000) -> WorkbookTransaction:
    return WorkbookTransaction(
        date="2026-01-05T10:00:00",
        amount=amount,
        description=description,
        currency="RUB",
        monori_category=category,
        monori_category_group=group,
    )


def _budget(category: str, group: str, month: int, amount: int = 222) -> WorkbookBudget:
    return WorkbookBudget(
        category=category,
        year=2026,
        month=month,
        amount=amount,
        group=group,
    )


def apply_workbook_for(
    c: DatabaseConnection,
    uid: int,
    parsed: ParsedWorkbook,
    account: int,
    budget_policy: str = "overwrite",
) -> WorkbookApplyResult:
    result = applymod.apply_workbook(c, uid, parsed, {"RUB:": account}, budget_policy)
    c.commit()
    return result


def _resolve(
    c: DatabaseConnection,
    uid: int,
    account: int,
    tx: WorkbookTransaction,
    declared: ParsedWorkbook | None = None,
) -> tuple[str, str]:
    sheet = (
        dataclasses.replace(declared, transactions=[tx])
        if declared
        else _catalog(transactions=[tx])
    )
    apply_workbook_for(c, uid, sheet, account)
    return _stamped(c, tx.description)


def _stamped(c: DatabaseConnection, description: str) -> tuple[str, str]:
    row = c.execute(
        "SELECT g.name, cat.name FROM transactions t"
        " LEFT JOIN categories cat ON cat.id = t.category_id"
        " LEFT JOIN category_groups g ON g.id = cat.group_id"
        " WHERE t.description = ?",
        (description,),
    ).fetchone()
    assert row is not None
    return (str(row[0]), str(row[1]))


def _cell(c: DatabaseConnection, category_id: int, month: int) -> int | None:
    row = c.execute(
        "SELECT amount FROM budgets WHERE category_id=? AND year=2026 AND month=?",
        (category_id, month),
    ).fetchone()
    return None if row is None else int(row[0])


def _cid(c: DatabaseConnection, group: str) -> int:
    row = c.execute(
        "SELECT cat.id FROM categories cat JOIN category_groups g ON g.id = cat.group_id"
        " WHERE g.name=? ORDER BY cat.id",
        (group,),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _gid(c: DatabaseConnection, group: str) -> int:
    row = c.execute("SELECT id FROM category_groups WHERE name=?", (group,)).fetchone()
    assert row is not None
    return int(row[0])


def _group_rows(c: DatabaseConnection, uid: int) -> list[tuple[int, str, int]]:
    rows = c.execute(
        "SELECT id, name, sort FROM category_groups WHERE user_id=? ORDER BY id",
        (uid,),
    ).fetchall()
    return [(int(row[0]), str(row[1]), int(row[2])) for row in rows]


def _category_rows(c: DatabaseConnection, uid: int) -> list[tuple[int, str, int, str]]:
    rows = c.execute(
        "SELECT cat.id, cat.name, cat.sort, cat.keywords FROM categories cat"
        " JOIN category_groups g ON g.id = cat.group_id WHERE g.user_id=? ORDER BY cat.id",
        (uid,),
    ).fetchall()
    return [(int(row[0]), str(row[1]), int(row[2]), str(row[3])) for row in rows]


def _drop_group(c: DatabaseConnection, group: str) -> None:
    c.execute(
        "DELETE FROM categories WHERE group_id = (SELECT id FROM category_groups WHERE name=?)",
        (group,),
    )
    c.execute("DELETE FROM category_groups WHERE name=?", (group,))
    c.commit()


SORT_LABELS: tuple[_Label, ...] = ("s",)
TEXT_SORT_SQL = "UPDATE categories SET sort = 'oops'"
_UPSERT_ARGS: _Args = ([], {})
_PROBE_ARGS: Mapping[str, _Args] = {
    "_upsert_categories": _UPSERT_ARGS,
    "_category_index": (),
    "_upsert_groups": ([],),
}
BLOB_PROBES: tuple[tuple[str, str, _Label], ...] = (
    ("UPDATE categories SET name = x'414243'", "_upsert_categories", "name"),
    ("UPDATE categories SET name = x'414243'", "_category_index", "name"),
    ("UPDATE category_groups SET name = x'414243'", "_upsert_groups", "name"),
    ("UPDATE budgets SET year = x'414243'", "budget_conflicts", "year"),
)


@pytest.mark.parametrize("label", SORT_LABELS)
def test_a_text_value_where_the_highest_sort_is_read_names_the_alias(
    tmp_path: pathlib.Path,
    label: _Label,
) -> None:
    """
    Text where the highest sort of a group is read aborts naming the alias.

    The aggregate is selected under its own alias rather than under the column it
    aggregates, so the refusal has to name that alias, which no copy of the column
    name and no other label in the reader can produce.
    """
    c, uid, _ = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    c.execute(TEXT_SORT_SQL)

    with pytest.raises(RowTypeError) as caught:
        _reader("_upsert_categories")(c, uid, *_UPSERT_ARGS)

    assert _label(caught.value) == label


@pytest.mark.parametrize(("statement", "name", "label"), BLOB_PROBES)
def test_every_reader_refuses_a_blob_in_the_column_it_validates(
    tmp_path: pathlib.Path,
    statement: str,
    name: str,
    label: _Label,
) -> None:
    """
    A blob reaches every catalog reader and each one refuses its own column.

    SQLite lets a blob through wherever a reader declared text and lets text
    through where it declared an integer, so four reads of four different
    statements have to refuse four different columns, and a label that was shared,
    shifted or dropped reports something else than what actually broke.
    """
    c, uid, account = _db_with_account(tmp_path)
    _seed_catalog(c, uid, ("Alpha",))
    if name == "budget_conflicts":
        c.execute(
            "INSERT INTO budgets (category_id, year, month, amount) VALUES (?, 2026, 6, 222)",
            (_cid(c, "Alpha"),),
        )
    c.execute(statement)

    with pytest.raises(RowTypeError) as caught:
        _reader(name)(c, uid, *_PROBE_ARGS.get(name, ([],)))

    assert _label(caught.value) == label
    assert account


def _db(tmp_path: pathlib.Path) -> tuple[DatabaseConnection, int]:
    c = dbmod.connect(str(tmp_path / "t.db"))
    c.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 'now')",
    )
    user = c.execute("SELECT id FROM users").fetchone()
    assert user is not None
    return c, int(user[0])


def _db_with_account(tmp_path: pathlib.Path) -> tuple[DatabaseConnection, int, int]:
    c, uid = _db(tmp_path)
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, 'Card', 'card', 'RUB', 1)",
        (uid,),
    )
    c.commit()
    account = c.execute("SELECT id FROM accounts").fetchone()
    assert account is not None
    return c, uid, int(account[0])


def _seed_catalog(c: DatabaseConnection, uid: int, groups: tuple[str, ...]) -> None:
    for sort, group in enumerate(groups, start=1):
        c.execute(
            "INSERT INTO category_groups (user_id, name, sort, type_id)"
            " VALUES (?, ?, ?, (SELECT id FROM category_group_types WHERE type='expense'))",
            (uid, group, sort),
        )
        group_id = c.execute("SELECT id FROM category_groups WHERE name=?", (group,)).fetchone()
        assert group_id is not None
        c.execute(
            "INSERT INTO categories (group_id, name, keywords, sort)"
            " VALUES (?, 'Groceries', '', 3)",
            (int(group_id[0]),),
        )
    c.commit()
