# Copyright (c) 2026
"""
Writes a parsed workbook (see ``importer.parse_workbook``) into the.

database for one user. The caller owns the connection and the commit.
"""

import datetime as dt
from collections.abc import Iterable, Mapping

from monori.server.app.db_records import db_int, db_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import ImportRow, tx_hash
from monori.server.app.ingest import (
    DeliveryScope,
    PeriodDelta,
    commit_rows,
    dedup_text,
    historical_day_counts,
    reserve_exact_rows,
)
from monori.server.app.workbook.models import (
    ParsedWorkbook,
    WorkbookApplyResult,
    WorkbookBatchResult,
    WorkbookBudget,
    WorkbookCategory,
    WorkbookGroup,
    WorkbookTransaction,
)
from monori.server.app.workbook.parser import account_slot


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S")


def _upsert_groups(
    c: DatabaseConnection,
    uid: int,
    groups: Iterable[WorkbookGroup],
) -> tuple[dict[str, int], int]:
    existing = {
        db_str(r["name"], "name"): db_int(r["id"], "id")
        for r in c.execute("SELECT id, name FROM category_groups WHERE user_id=?", (uid,))
    }
    created = 0
    ids: dict[str, int] = {}
    for g in groups:
        if g.name in existing:
            ids[g.name] = existing[g.name]
            continue
        cur = c.execute(
            "INSERT INTO category_groups (user_id, name, sort, type_id)"
            " VALUES (?, ?, ?, (SELECT id FROM category_group_types WHERE type=?))",
            (uid, g.name, g.sort, g.kind),
        )
        group_id = db_int(cur.lastrowid, "inserted group row id")
        ids[g.name] = group_id
        created += 1
    return ids, created


def _upsert_categories(
    c: DatabaseConnection,
    uid: int,
    categories: Iterable[WorkbookCategory],
    group_ids: Mapping[str, int],
) -> tuple[dict[tuple[str, str], int], int]:
    existing = {
        (db_int(r["group_id"], "group_id"), db_str(r["name"], "name")): db_int(r["id"], "id")
        for r in c.execute(
            "SELECT c.id, c.group_id, c.name FROM categories c"
            " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?",
            (uid,),
        )
    }
    max_sort = {
        db_int(r["group_id"], "group_id"): db_int(r["s"], "s")
        for r in c.execute(
            "SELECT c.group_id, MAX(c.sort) s FROM categories c"
            " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?"
            " GROUP BY c.group_id",
            (uid,),
        )
    }
    created = 0
    ids: dict[tuple[str, str], int] = {}
    for cat in categories:
        gid = group_ids.get(cat.group)
        if gid is None:
            continue
        key = (gid, cat.name)
        if key in existing:
            ids[(_norm(cat.group), _norm(cat.name))] = existing[key]
            continue
        sort = max_sort.get(gid, -1) + 1
        max_sort[gid] = sort
        cur = c.execute(
            "INSERT INTO categories (group_id, name, keywords, sort) VALUES (?, ?, ?, ?)",
            (gid, cat.name, cat.keywords, sort),
        )
        category_id = db_int(cur.lastrowid, "inserted category row id")
        ids[(_norm(cat.group), _norm(cat.name))] = category_id
        created += 1
    return ids, created


def _category_index(c: DatabaseConnection, uid: int) -> tuple[dict[str, list[int]], dict[int, int]]:
    """Resolve legacy names and validate directions for all workbook categories."""
    index: dict[str, list[int]] = {}
    signs: dict[int, int] = {}
    for r in c.execute(
        "SELECT c.id, c.name, t.transaction_sign FROM categories c"
        " JOIN category_groups g ON g.id=c.group_id"
        " JOIN category_group_types t ON t.id=g.type_id WHERE g.user_id=?"
        " ORDER BY c.sort, c.id",
        (uid,),
    ):
        name = _norm(db_str(r["name"], "name"))
        category_id = db_int(r["id"], "id")
        index.setdefault(name, []).append(category_id)
        signs[category_id] = db_int(r["transaction_sign"], "transaction_sign")
    return index, signs


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()


def _drop_already_present(
    rows: Iterable[WorkbookTransaction],
    counts: Mapping[tuple[str, int, str], int],
) -> tuple[list[WorkbookTransaction], int]:
    seen: dict[tuple[str, int, str], int] = {}
    kept: list[WorkbookTransaction] = []
    dropped = 0
    for row in rows:
        key = (row.date[:10], row.amount, dedup_text(row.description))
        n = seen.get(key, 0)
        seen[key] = n + 1
        if n < counts.get(key, 0):
            dropped += 1
        else:
            kept.append(row)
    return kept, dropped


def _import_transactions(
    c: DatabaseConnection,
    uid: int,
    transactions: Iterable[WorkbookTransaction],
    mapping: Mapping[str, int],
    category_ids: Mapping[tuple[str, str], int],
) -> tuple[int, int, list[WorkbookBatchResult], list[str], int, int]:
    """
    Preserve compatible assignments; blanks and direction mismatches stay uncategorized.

    Imported keywords are retained for transactions added *after* migration,
    where the normal import/sync pipeline applies them.
    """
    index, signs = _category_index(c, uid)

    delivery = list(transactions)
    hashes = [
        tx_hash(mapping[account_slot(tx)], tx.date, tx.amount, tx.description) for tx in delivery
    ]
    matched, reserved = reserve_exact_rows(c, uid, hashes)
    pending: dict[int, list[WorkbookTransaction]] = {}
    for i, tx in enumerate(delivery):
        if i not in matched:
            pending.setdefault(mapping[account_slot(tx)], []).append(tx)
    already = len(matched)
    kept: list[WorkbookTransaction] = []
    for target, items in pending.items():
        counts = historical_day_counts(
            c,
            uid,
            scope=DeliveryScope(target, reserved, len(set(mapping.values())) == 1, workbook=True),
        )
        fresh, dropped = _drop_already_present(items, counts)
        already += dropped
        kept.extend(fresh)
    transactions = kept
    by_account: dict[int, list[ImportRow]] = {}
    unmatched: set[str] = set()
    blank = 0
    for tx in transactions:
        account_id = mapping[account_slot(tx)]
        named = tx.monori_category
        if named:
            category_id = _mapped_category(tx, category_ids, index, signs)
            if category_id is None:
                unmatched.add(named)
        else:
            category_id = None
            blank += 1
        row = ImportRow(
            date=tx.date,
            amount=tx.amount,
            description=tx.description,
            bank_category=tx.bank_category,
            mcc=tx.mcc,
            currency=tx.currency,
            card=tx.marker,
            category_id=category_id,
        )
        by_account.setdefault(account_id, []).append(row)
    inserted = skipped = 0
    batches: list[WorkbookBatchResult] = []
    for account_id, rows in sorted(by_account.items()):
        cur = c.execute(
            "INSERT INTO import_batches (account_id, source, created_at) VALUES (?, 'workbook', ?)",
            (account_id, _now()),
        )
        batch_id = db_int(cur.lastrowid, "inserted import batch row id")
        ins, skip = commit_rows(
            c,
            account_id,
            PeriodDelta([row.to_sync_dict() for row in rows], 0),
            source=TransactionSource.WORKBOOK,
            batch_id=batch_id,
        )
        c.execute(
            "UPDATE import_batches SET inserted=?, skipped=? WHERE id=?",
            (ins, skip, batch_id),
        )
        inserted += ins
        skipped += skip
        batches.append(WorkbookBatchResult(account_id, batch_id, ins))
    return inserted, skipped + already, batches, sorted(unmatched), blank, already


def _import_budgets(
    c: DatabaseConnection,
    budgets: Iterable[WorkbookBudget],
    category_ids: Mapping[tuple[str, str], int],
    *,
    overwrite: bool,
) -> tuple[int, int]:
    written = skipped = 0
    by_name: dict[str, list[int]] = {}
    for (_, name), category_id in category_ids.items():
        by_name.setdefault(name, []).append(category_id)
    for cell in budgets:
        normalized_name = _norm(cell.category)
        cid = category_ids.get((_norm(cell.group), normalized_name)) if cell.group else None
        legacy = by_name.get(normalized_name, [])
        if cid is None and not cell.group and len(legacy) == 1:
            cid = legacy[0]
        if cid is None:
            skipped += 1
            continue
        if overwrite:
            c.execute(
                """INSERT INTO budgets (category_id, year, month, amount) VALUES (?, ?, ?, ?)
                   ON CONFLICT(category_id, year, month) DO UPDATE SET amount=excluded.amount""",
                (cid, cell.year, cell.month, cell.amount),
            )
            written += 1
        else:
            cur = c.execute(
                """INSERT INTO budgets (category_id, year, month, amount) VALUES (?, ?, ?, ?)
                   ON CONFLICT(category_id, year, month) DO NOTHING""",
                (cid, cell.year, cell.month, cell.amount),
            )
            if cur.rowcount:
                written += 1
            else:
                skipped += 1
    return written, skipped


def budget_conflicts(c: DatabaseConnection, uid: int, budgets: Iterable[WorkbookBudget]) -> int:
    """
    Count workbook budget cells that collide with the user's existing budgets.

    (category matched by name, same year and month) — the only case where the.
    overwrite/skip choice makes a difference.
    """
    existing = {
        (
            db_str(r["name"], "name"),
            db_int(r["year"], "year"),
            db_int(r["month"], "month"),
        )
        for r in c.execute(
            "SELECT cat.name AS name, b.year AS year, b.month AS month FROM budgets b"
            " JOIN categories cat ON cat.id = b.category_id"
            " JOIN category_groups g ON g.id = cat.group_id WHERE g.user_id=?",
            (uid,),
        )
    }
    return sum(1 for cell in budgets if (cell.category, cell.year, cell.month) in existing)


def apply_workbook(
    c: DatabaseConnection,
    uid: int,
    parsed: ParsedWorkbook,
    mapping: Mapping[str, int],
    budget_policy: str = "overwrite",
) -> WorkbookApplyResult:
    """
    Handle ``mapping``: marker -> account id (all markers must be present and owned).

    Returns a result summary dict. Does not commit.
    """
    group_ids, groups_created = _upsert_groups(c, uid, parsed.groups)
    category_ids, categories_created = _upsert_categories(c, uid, parsed.categories, group_ids)
    inserted, skipped, batches, unmatched, blank, already = _import_transactions(
        c,
        uid,
        parsed.transactions,
        mapping,
        category_ids,
    )
    budgets_written, budgets_skipped = _import_budgets(
        c,
        parsed.budgets,
        category_ids,
        overwrite=budget_policy == "overwrite",
    )
    warnings: list[str] = []
    if already:
        warnings.append(
            f"{already} rows are already in monori — delivered by a bank sync or an"
            " earlier import, possibly onto a different account — and were not"
            " imported again",
        )
    if blank:
        warnings.append(
            f"{blank} rows carry no category in the sheet and were imported uncategorized"
            " — typically transfers between your own accounts, which the spreadsheet"
            " leaves out of the budget as well",
        )
    if unmatched:
        warnings.append(
            f"{len(unmatched)} category names in the sheet match nothing in monori"
            f" — those rows were left uncategorized rather than guessed:"
            f" {', '.join(unmatched[:10])}",
        )
    return WorkbookApplyResult(
        groups_created=groups_created,
        categories_created=categories_created,
        inserted=inserted,
        skipped=skipped,
        batches=batches,
        budgets_written=budgets_written,
        budgets_skipped=budgets_skipped,
        warnings=warnings,
    )


def _mapped_category(
    tx: WorkbookTransaction,
    category_ids: Mapping[tuple[str, str], int],
    index: dict[str, list[int]],
    signs: dict[int, int],
) -> int | None:
    named = tx.monori_category
    category_id = (
        category_ids.get((_norm(tx.monori_category_group), _norm(named)))
        if tx.monori_category_group
        else None
    )
    legacy = index.get(_norm(named), [])
    if category_id is None and not tx.monori_category_group and len(legacy) == 1:
        category_id = legacy[0]
    if category_id is not None and tx.amount * signs[category_id] < 0:
        category_id = None

    return category_id
