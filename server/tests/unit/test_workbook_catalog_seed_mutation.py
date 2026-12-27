# Copyright (c) 2026
"""
Pin how the category catalog is seeded from a grid or a stated sheet.

Both catalog builders keep the *first* group inserted for a given name, so the
exact kind that reaches ``add_group`` decides what the imported structure looks
like. Two code paths feed that catalog and neither is visible from a
whole-import test:

``_add_grid_categories`` runs when a workbook states no category sheet. It
synthesises the Inflow/Income pair only when no year grid mentions an income
section, and it walks every year bucket newest-first so the most recent sheet
owns a label that reappears across years.

``_add_stated_categories`` runs when the categories *are* stated. For each
category row it back-fills a group the group table left out, and that back-fill
has to hand ``add_group`` the concrete ``"income"``/``"expense"`` literal the
group is supposed to carry -- the low-level add validates the kind, so a guard
that collapses to ``None`` or a swapped default is a structural corruption, not a
cosmetic difference.

These drive both functions against the smallest inputs that expose the boundary:
an income grid versus an expense grid, a stated sheet whose category row names a
group the table omits, and the live-before-archive ordering.
"""

from openpyxl import Workbook

from monori.server.app.workbook import spec
from monori.server.app.workbook.catalog import (
    _add_grid_categories,
    _add_stated_categories,
    _CategoryCatalog,
    _SheetData,
)
from monori.server.app.workbook.sheet_values import (
    INCOME_CATEGORY,
    INCOME_GROUP,
    YearSection,
    YearSheetRow,
)


def year(year_number: int, sections: list[YearSection]) -> YearSheetRow:
    """Handle year."""
    return YearSheetRow(
        year=year_number,
        months=[1],
        cats={},
        income={},
        available={},
        seeds={},
        seed=None,
        sections=sections,
    )


def sheets(
    live: dict[int, YearSheetRow],
    archive: dict[int, YearSheetRow],
) -> _SheetData:
    """Handle sheets."""
    plain = dict(live)
    plain.update(archive)
    return _SheetData(
        transactions=[],
        keywords={},
        archive_years=archive,
        live_years=live,
        plain_sheets=plain,
        seam_year=-1,
        seam_sheet=None,
    )


def group_kinds(catalog: _CategoryCatalog) -> dict[str, str]:
    """Handle group kinds."""
    return {group.name: group.kind for group in catalog.groups}


def category_groups(catalog: _CategoryCatalog) -> dict[str, str]:
    """Handle category groups."""
    return {category.name: category.group for category in catalog.categories}


def stated_workbook(rows: list[list[str | int | None]]) -> Workbook:
    """Handle stated workbook."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = spec.SHEET_CATEGORIES
    for row in rows:
        ws.append(row)
    return wb


def test_an_income_grid_does_not_synthesise_the_inflow_pair() -> None:
    """
    Leave the Inflow group out when a grid section already carries it.

    The synthetic pair only exists for workbooks with no income anywhere; if the
    income guard flipped or widened, an expense grid would still get one, or an
    income grid would double-seed, and the imported tree gains a phantom inflow.
    """
    catalog = _CategoryCatalog(keywords={})
    live = {2026: year(2026, [YearSection(name="Salary", kind="income", rows=[(0, "Pay")])])}
    _add_grid_categories(sheets(live, {}), catalog, stated=False, warnings=[])
    assert INCOME_GROUP not in catalog.group_names
    assert category_groups(catalog) == {"Pay": "Salary"}


def test_a_purely_expense_grid_synthesises_the_inflow_pair() -> None:
    """
    Seed Inflow/Income when every grid section is an expense.

    With no stated sheet and no income in sight, the importer needs a default
    inflow target; the guard must fire exactly here so income transactions land.
    """
    catalog = _CategoryCatalog(keywords={})
    live = {2026: year(2026, [YearSection(name="Groceries", kind="expense", rows=[(0, "Food")])])}
    _add_grid_categories(sheets(live, {}), catalog, stated=False, warnings=[])
    assert group_kinds(catalog)[INCOME_GROUP] == "income"
    assert category_groups(catalog) == {"Income": INCOME_GROUP, "Food": "Groceries"}


def test_stated_workbooks_never_synthesise_the_inflow_pair() -> None:
    """
    Suppress the synthetic pair whenever categories were stated explicitly.

    A stated sheet already owns the inflow decision; if the ``not stated`` half of
    the guard dropped, a stated expense-only workbook would silently gain an
    Income category the user never declared.
    """
    catalog = _CategoryCatalog(keywords={})
    live = {2026: year(2026, [YearSection(name="Groceries", kind="expense", rows=[(0, "Food")])])}
    _add_grid_categories(sheets(live, {}), catalog, stated=True, warnings=[])
    assert INCOME_GROUP not in catalog.group_names
    assert catalog.groups == []
    assert catalog.categories == []


def test_year_sections_are_added_newest_year_first() -> None:
    """
    Contribute the most recent year's group before an older one.

    ``Food`` lives in a 2026 section (expense) and a 2025 section (income); the
    first insert wins, so newest-first must bind ``Food`` to the 2026 expense
    group. A reversed walk would bind it to the stale income section.
    """
    catalog = _CategoryCatalog(keywords={})
    live = {
        2026: year(2026, [YearSection(name="Food", kind="expense", rows=[(0, "Food")])]),
        2025: year(2025, [YearSection(name="Food", kind="income", rows=[(0, "Food")])]),
    }
    _add_grid_categories(sheets(live, {}), catalog, stated=False, warnings=[])
    assert group_kinds(catalog)["Food"] == "expense"
    assert catalog.groups[0].name == "Food"


def test_live_years_are_walked_before_archive_years() -> None:
    """
    Seed live-year groups ahead of archived ones within the same import.

    ``Travel`` sits in an archived 2024 grid (income) and a live 2025 grid
    (expense). The live bucket feeds the catalog first, so the live expense group
    wins rather than an old sheet mislabelling ``Travel`` as income.
    """
    catalog = _CategoryCatalog(keywords={})
    live = {2025: year(2025, [YearSection(name="Travel", kind="expense", rows=[(0, "Travel")])])}
    archive = {2024: year(2024, [YearSection(name="Travel", kind="income", rows=[(0, "Travel")])])}
    _add_grid_categories(sheets(live, archive), catalog, stated=False, warnings=[])
    assert group_kinds(catalog)["Travel"] == "expense"
    assert catalog.groups[0].name == "Travel"


def test_stated_backfill_carries_the_category_group_kind() -> None:
    """
    Back-fill a table-omitted group with the category's own income kind.

    One category sheet carries both the group table (``sort | group | IN/OUT``)
    and the category rows (``sort | group | category | keywords``). The first
    row is an IN group row, so it sets ``group_rows_seen`` and suppresses the
    derived-group fallback: the only code that can create the ``Bonus`` group is
    the category back-fill for the second row, whose column 2 is an integer sort
    (no IN/OUT marker), so its own ``group_kind`` is ``None`` and ``add_group``
    must fall through the ``or "expense"`` default. The group kind is a
    validated literal, so a guard that drops to ``None`` or swaps the default
    raises instead of importing a corrupted structure.
    """
    catalog = _CategoryCatalog(keywords={})
    wb = stated_workbook([["Salary", 3, spec.TYPE_IN], [5, "Bonus", "BigBonus", "kw"]])
    _add_stated_categories(wb, catalog, [])
    assert group_kinds(catalog) == {"Salary": "income", "Bonus": "expense"}
