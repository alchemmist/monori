# Copyright (c) 2026
"""Workbook category discovery and budget assembly."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from openpyxl import Workbook

from monori.server.app.workbook import spec
from monori.server.app.workbook.models import (
    WorkbookBudget as WorkbookBudgetRow,
)
from monori.server.app.workbook.models import (
    WorkbookCategory as WorkbookCategoryRow,
)
from monori.server.app.workbook.models import (
    WorkbookGroup as WorkbookGroupRow,
)
from monori.server.app.workbook.models import (
    WorkbookTransaction as WorkbookTransactionRow,
)
from monori.server.app.workbook.sheet_values import (
    INCOME_CATEGORY,
    INCOME_GROUP,
    OTHER_GROUP,
    CategoryKey,
    YearSheetRow,
    _group_kind,
)
from monori.server.app.workbook.year_grid import (
    _kind_of,
    _parse_categories,
)


@dataclass(slots=True)
class _SheetData:
    transactions: list[WorkbookTransactionRow]
    keywords: dict[str, str]
    archive_years: dict[int, YearSheetRow]
    live_years: dict[int, YearSheetRow]
    plain_sheets: dict[int, YearSheetRow]
    seam_year: int
    seam_sheet: YearSheetRow | None

    @property
    def has_years(self) -> bool:
        return bool(self.live_years or self.archive_years)

    @property
    def sources(self) -> list[YearSheetRow]:
        return list(self.archive_years.values()) + list(self.live_years.values())


@dataclass(slots=True)
class _CategoryCatalog:
    keywords: dict[str, str]
    groups: list[WorkbookGroupRow] = field(default_factory=list)
    categories: list[WorkbookCategoryRow] = field(default_factory=list)
    group_names: set[str] = field(default_factory=set)
    category_groups: dict[str, set[str]] = field(default_factory=dict)

    def add_group(
        self,
        name: str,
        kind: Literal["income", "expense"],
        sort: int | None = None,
    ) -> None:
        if name not in self.group_names:
            self.group_names.add(name)
            self.groups.append(
                WorkbookGroupRow(
                    name=name, sort=len(self.groups) if sort is None else sort, kind=kind
                ),
            )

    def add_category(
        self,
        name: str,
        group: str,
        keywords_text: str | None = None,
        group_kind: Literal["income", "expense"] | None = None,
        group_sort: int = 0,
    ) -> None:
        groups = self.category_groups.setdefault(name, set())
        if group not in groups:
            groups.add(group)
            self.categories.append(
                WorkbookCategoryRow(
                    group=group,
                    group_kind=group_kind,
                    group_sort=group_sort,
                    name=name,
                    keywords=keywords_text
                    if keywords_text is not None
                    else self.keywords.get(name, ""),
                ),
            )

    def income_category(self) -> CategoryKey:
        income_category = next(
            (
                (category.group, category.name)
                for category in self.categories
                if category.name == INCOME_CATEGORY
                or _kind_of(category.group, self.groups) == "income"
            ),
            None,
        )
        if income_category is None:
            self.add_group(INCOME_GROUP, "income")
            self.add_category(INCOME_CATEGORY, INCOME_GROUP)
            return INCOME_GROUP, INCOME_CATEGORY
        return income_category


def _build_catalog(
    wb: Workbook,
    sheets: _SheetData,
    warnings: list[str],
) -> _CategoryCatalog:
    catalog = _CategoryCatalog(sheets.keywords)
    stated = _add_stated_categories(wb, catalog, warnings)
    _add_grid_categories(sheets, catalog, stated=stated, warnings=warnings)
    _add_transaction_categories(sheets.transactions, catalog)
    return catalog


def _add_stated_categories(
    wb: Workbook,
    catalog: _CategoryCatalog,
    warnings: list[str],
) -> bool:
    stated_warnings: list[str] = []
    stated_groups, stated_categories = (
        _parse_categories(wb[spec.SHEET_CATEGORIES], stated_warnings)
        if spec.SHEET_CATEGORIES in wb.sheetnames
        else ([], [])
    )
    if not stated_categories:
        _warn_missing_categories(stated_warnings, warnings)
        return False
    warnings.extend(stated_warnings)
    for group in stated_groups:
        catalog.add_group(group.name, group.kind, group.sort)
    for category in stated_categories:
        catalog.add_group(category.group, category.group_kind or "expense", category.group_sort)
        catalog.add_category(
            category.name,
            category.group,
            category.keywords,
            category.group_kind,
            category.group_sort,
        )
    return True


def _warn_missing_categories(
    stated_warnings: list[str],
    warnings: list[str],
) -> None:
    if stated_warnings:
        warnings.append(
            f"Categories: no category rows recognized ({len(stated_warnings)} rows skipped),"
            " structure taken from the year grids",
        )


def _add_grid_categories(
    sheets: _SheetData,
    catalog: _CategoryCatalog,
    *,
    stated: bool,
    warnings: list[str],
) -> None:
    all_sections = [
        section
        for years in (sheets.live_years, sheets.archive_years)
        for year in years
        for section in years[year].sections
    ]
    if (
        not stated
        and all_sections
        and not any(section.kind == "income" for section in all_sections)
    ):
        catalog.add_group(INCOME_GROUP, "income")
        catalog.add_category(INCOME_CATEGORY, INCOME_GROUP)
    for years in (sheets.live_years, sheets.archive_years):
        for year in sorted(years, reverse=True):
            _add_year_sections(year, years[year], catalog, stated=stated, warnings=warnings)


def _add_year_sections(
    year: int,
    source: YearSheetRow,
    catalog: _CategoryCatalog,
    *,
    stated: bool,
    warnings: list[str],
) -> None:
    for section in source.sections:
        if stated:
            _warn_unknown_section_rows(year, section.rows, catalog, warnings)
            continue
        catalog.add_group(section.name, _group_kind(section.kind) or "expense")
        for _, name in section.rows:
            catalog.add_category(name, section.name)


def _warn_unknown_section_rows(
    year: int,
    rows: Iterable[tuple[int, str]],
    catalog: _CategoryCatalog,
    warnings: list[str],
) -> None:
    for _, name in rows:
        if name not in catalog.category_groups:
            warnings.append(f"{year}: unknown row label skipped: {name[:60]}")


def _add_transaction_categories(
    transactions: Iterable[WorkbookTransactionRow],
    catalog: _CategoryCatalog,
) -> None:
    named_only, supplied = _missing_names(transactions, catalog)
    for (group, name), amounts in supplied.items():
        kind: Literal["income", "expense"] = (
            "income" if all(amount >= 0 for amount in amounts) else "expense"
        )
        catalog.add_group(group, kind)
        catalog.add_category(name, group, group_kind=kind)
    income_group = next((group.name for group in catalog.groups if group.kind == "income"), None)
    expense_group = next((group.name for group in catalog.groups if group.kind != "income"), None)
    for name, amounts in named_only.items():
        income_group, expense_group = _add_transaction_category(
            name,
            amounts,
            catalog,
            income_group,
            expense_group,
        )


def _add_transaction_category(
    name: str,
    amounts: list[int],
    catalog: _CategoryCatalog,
    income_group: str | None,
    expense_group: str | None,
) -> tuple[str | None, str | None]:
    if all(amount >= 0 for amount in amounts):
        if income_group is None:
            catalog.add_group(INCOME_GROUP, "income")
            income_group = INCOME_GROUP
        catalog.add_category(name, income_group)
        return income_group, expense_group
    if expense_group is None:
        catalog.add_group(OTHER_GROUP, "expense")
        expense_group = OTHER_GROUP
    catalog.add_category(name, expense_group)
    return income_group, expense_group


def _collect_budgets(sheets: _SheetData, catalog: _CategoryCatalog) -> list[WorkbookBudgetRow]:
    budgets: list[WorkbookBudgetRow] = []
    for source in sheets.sources:
        for (group, name), entry in source.cats.items():
            if name not in catalog.category_groups:
                continue
            for month, amount in entry.budgets.items():
                if amount:
                    budgets.append(
                        WorkbookBudgetRow(
                            category=name,
                            year=source.year,
                            month=month,
                            amount=amount,
                            group=group,
                        ),
                    )
    return budgets


def _missing_names(
    transactions: Iterable[WorkbookTransactionRow], catalog: _CategoryCatalog
) -> tuple[dict[str, list[int]], dict[CategoryKey, list[int]]]:
    named_only: dict[str, list[int]] = {}
    supplied: dict[CategoryKey, list[int]] = {}
    for transaction in transactions:
        name = transaction.monori_category
        group = transaction.monori_category_group
        if name and group and group not in catalog.category_groups.get(name, set()):
            supplied.setdefault((group, name), []).append(transaction.amount)
        elif name and name not in catalog.category_groups:
            named_only.setdefault(name, []).append(transaction.amount)
    return named_only, supplied
