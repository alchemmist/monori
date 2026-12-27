# Copyright (c) 2026
"""Year grid layout detection and monthly summary decoding."""

from collections.abc import Iterable

from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.worksheet.worksheet import Worksheet

from monori.server.app.workbook import spec
from monori.server.app.workbook.models import (
    WorkbookCategory as WorkbookCategoryRow,
)
from monori.server.app.workbook.models import (
    WorkbookGroup as WorkbookGroupRow,
)
from monori.server.app.workbook.sheet_values import (
    BALANCE_HEADERS,
    BUDGET_HEADERS,
    LABEL_HEADERS,
    MIN_LAYOUT_BASES,
    MONTHS_IN_YEAR,
    OUTFLOW_HEADERS,
    SKIP_LABELS,
    UNBUDGETED_LABELS,
    LayoutRow,
    YearCategoryRow,
    YearSection,
    YearSheetRow,
    _group_kind,
    _kop,
    _month_num,
    _s,
    _unquote,
)


def _layout_bases(ws: Worksheet, row_number: int) -> list[int]:
    return [
        column
        for column in range(1, ws.max_column + 1)
        if _s(ws.cell(row_number, column)) in BUDGET_HEADERS
    ]


def _layout_offsets(ws: Worksheet, row_number: int, first_base: int) -> tuple[int, int] | None:
    out_off = bal_off = None
    for column in range(first_base + 1, ws.max_column + 1):
        value = _s(ws.cell(row_number, column))
        if value in OUTFLOW_HEADERS and out_off is None:
            out_off = column - first_base
        if value in BALANCE_HEADERS and bal_off is None:
            bal_off = column - first_base
    return (out_off, bal_off) if out_off is not None and bal_off is not None else None


def _layout_label_column(ws: Worksheet, header_row: int, first_base: int) -> int:
    for row_number in (header_row, header_row + 1):
        for column in range(1, first_base):
            if _s(ws.cell(row_number, column)) in LABEL_HEADERS:
                return column
    return _label_col(ws, header_row, first_base)


def _layout_start_month(ws: Worksheet, first_base: int) -> int:
    for row_number in (1, 2, 3):
        month = _month_num(ws.cell(row_number, first_base))
        if month is not None:
            return month
    return 1


def _find_layout(ws: Worksheet) -> LayoutRow | None:
    """
    Locates the month blocks of a year sheet by looking for the row that repeats.

    a Budgeted/Outflows/Balance header per month — which is the same grid in a.
    workbook we wrote and in the hand-kept spreadsheet, only sitting at a
    different row and labelled in a different language. Returns None when no
    such row exists, which is how a sheet says it is not a year grid at all.
    """
    for header_row in range(1, 11):
        bases = _layout_bases(ws, header_row)
        if len(bases) < MIN_LAYOUT_BASES:
            continue
        offsets = _layout_offsets(ws, header_row, bases[0])
        if offsets is None:
            continue
        out_off, bal_off = offsets
        return LayoutRow(
            header_row=header_row,
            bases=bases,
            out_off=out_off,
            bal_off=bal_off,
            label_col=_layout_label_column(ws, header_row, bases[0]),
            start_month=_layout_start_month(ws, bases[0]),
        )
    return None


def _label_col(ws: Worksheet, header_row: int, first_base: int) -> int:
    """
    Handle The category column when the grid never names it: of the columns left of the.

    first month block, the one carrying the most labels below the header.
    """
    best, best_count = 1, 0
    for c in range(1, first_base):
        count = sum(
            1
            for r in range(header_row + 1, min(ws.max_row, header_row + 60) + 1)
            if _s(ws.cell(r, c))
        )
        if count > best_count:
            best, best_count = c, count
    return best


def _kind_of(group_name: str, groups: Iterable[WorkbookGroupRow]) -> str:
    return next((g.kind for g in groups if g.name == group_name), "expense")


def _category_row(
    row: tuple[Cell | MergedCell, ...], warnings: list[str]
) -> WorkbookGroupRow | WorkbookCategoryRow | None:
    c1, c2, c3, c4 = (list(row) + [None] * 4)[:4]
    s1, s2, s3 = _s(c1), _s(c2), _s(c3)
    if s1 in ("Sort Order", "Category Group") or not any((s1, s2)):
        return None
    if s3 in (spec.TYPE_IN, spec.TYPE_OUT) and c2 is not None and isinstance(c2.value, int | float):
        name, _ = spec.strip_glyph(_unquote(s1))
        return WorkbookGroupRow(
            name=name, sort=int(c2.value), kind="income" if s3 == spec.TYPE_IN else "expense"
        )
    if c1 is not None and isinstance(c1.value, int | float) and all((s2, s3)):
        name, kind = spec.strip_glyph(_unquote(s2))
        return WorkbookCategoryRow(
            group=name,
            group_kind=_group_kind(kind),
            group_sort=int(c1.value),
            name=_unquote(s3),
            keywords=_unquote(_s(c4)),
        )
    warnings.append(f"Categories: unrecognized row skipped: {[s1, s2, s3]}")
    return None


def _parse_categories(
    ws: Worksheet,
    warnings: list[str],
) -> tuple[list[WorkbookGroupRow], list[WorkbookCategoryRow]]:
    """
    Handle Reads a category sheet that states the structure outright: category rows.

    (`sort | group | category | keywords`) and, when present, a group table.
    (`group | sort | IN/OUT`). Groups fall back to the ones the category rows
    name so a sheet missing that table still imports.
    """
    groups: list[WorkbookGroupRow] = []
    categories: list[WorkbookCategoryRow] = []
    for row in ws.iter_rows(min_row=1):
        item = _category_row(row, warnings)
        if isinstance(item, WorkbookGroupRow):
            groups.append(item)
        elif item is not None:
            categories.append(item)
    if not groups:
        seen: dict[str, WorkbookGroupRow] = {}
        for cat in categories:
            if cat.group not in seen:
                seen[cat.group] = WorkbookGroupRow(
                    name=cat.group,
                    sort=cat.group_sort,
                    kind=cat.group_kind or "expense",
                )
        groups = list(seen.values())
        if groups:
            warnings.append("Categories: group table missing, groups derived from category rows")
    return groups, categories


def _sheet_sections(ws: Worksheet, layout: LayoutRow) -> list[YearSection]:
    """
    Handle Splits the category area into (group, [(row, category), ...]) sections.

    A row whose label starts with a kind glyph opens a group; in the old
    glyph-less layout the first labelled row after a fully blank gap does.
    """
    label_col = layout.label_col
    sections: list[YearSection] = []
    current: YearSection | None = None
    in_gap = True
    for r in range(layout.header_row + 1, ws.max_row + 1):
        label = _s(ws.cell(r, label_col))
        if not label or label in SKIP_LABELS:
            in_gap = in_gap or not label
            if label in SKIP_LABELS:
                in_gap = True
            continue
        name, kind = spec.strip_glyph(label)
        if kind is not None or (in_gap and current is None) or (in_gap and current is not None):
            current = YearSection(name=name, kind=kind or "expense", rows=[])
            sections.append(current)
        elif current is None:
            current = YearSection(name=name, kind="expense", rows=[])
            sections.append(current)
        else:
            current.rows.append((r, label))
        in_gap = False
    return sections


def _summary_value(ws: Worksheet, base: int, labels: tuple[str, ...]) -> int | None:
    for r in range(1, 7):
        text = _s(ws.cell(r, base + 2))
        if any(text.startswith(lb) for lb in labels):
            return _kop(ws.cell(r, base + 1))
    return None


def _year_months(layout: LayoutRow) -> list[tuple[int, int]]:
    return [
        (layout.start_month + i, base)
        for i, base in enumerate(layout.bases)
        if layout.start_month + i <= MONTHS_IN_YEAR
    ]


def _year_categories(
    ws: Worksheet,
    layout: LayoutRow,
    months: list[tuple[int, int]],
    sections: list[YearSection],
) -> dict[tuple[str, str], YearCategoryRow]:
    cats: dict[tuple[str, str], YearCategoryRow] = {}
    for section in sections:
        for r, name in section.rows:
            entry = cats.setdefault(
                (section.name, name),
                YearCategoryRow(group=section.name),
            )
            for m, base in months:
                b = _kop(ws.cell(r, base))
                o = _kop(ws.cell(r, base + layout.out_off))
                bal = _kop(ws.cell(r, base + layout.bal_off))
                if b is not None:
                    entry.budgets[m] = b
                if o is not None:
                    entry.outflows[m] = o
                if bal is not None:
                    entry.balances[m] = bal
    return cats


def _year_summaries(
    ws: Worksheet,
    months: list[tuple[int, int]],
) -> tuple[dict[int, int], dict[int, int]]:
    income: dict[int, int] = {}
    available: dict[int, int] = {}
    for m, base in months:
        inc = _summary_value(ws, base, ("Income for", "Поступления в"))
        if inc is not None:
            income[m] = inc
        for r in (5, 6):
            label = _s(ws.cell(r + 1, base + 1))
            if label.startswith(("Available", "Доступный")):
                av = _kop(ws.cell(r, base + 1))
                if av is not None:
                    available[m] = av
                break
    return income, available


def _year_seeds(ws: Worksheet, months: list[tuple[int, int]]) -> dict[int, int]:
    seeds: dict[int, int] = {}
    for m, base in months:
        carried = _summary_value(ws, base, UNBUDGETED_LABELS)
        if carried is not None:
            seeds[m] = carried
    return seeds


def _parse_year_sheet(ws: Worksheet, year: int, layout: LayoutRow) -> YearSheetRow:
    months = _year_months(layout)
    sections = _sheet_sections(ws, layout)
    cats = _year_categories(ws, layout, months, sections)
    income, available = _year_summaries(ws, months)
    seeds = _year_seeds(ws, months)
    return YearSheetRow(
        year=year,
        months=[m for m, _ in months],
        cats=cats,
        income=income,
        available=available,
        seeds=seeds,
        seed=seeds.get(months[0][0]) if months else None,
        sections=sections,
    )
