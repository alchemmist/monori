# Copyright (c) 2026
"""
Shared ingestion pipeline: turn parsed statement rows into transactions.

Both the manual paste import (``/api/import/commit``) and automated connector
syncs funnel through :func:`commit_rows`, so dedup and insertion behave
identically no matter where the rows came from. The hash is always recomputed
here and never trusted from the caller, so a re-submit or a re-sync can never
create duplicates.
"""

import json
from collections.abc import Iterable, Mapping

from monori.server.app.connectors.base import SyncRow
from monori.server.app.currencies import normalize
from monori.server.app.currencies import validate as validate_currency
from monori.server.app.db_records import db_int, db_optional_str, db_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import (
    CategoryDefinition,
    CategoryRule,
    build_rules,
    categorize,
    tx_hash,
)
from monori.server.app.money import (
    account_currency,
    base_currency_of_account,
    to_base,
    validate_account_valuations,
)

INSERT_SQL = """INSERT INTO transactions
   (date, amount, currency, base_amount, description, bank_category, mcc, category_id,
    account_id, batch_id, hash, source)
   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def load_rules(c: DatabaseConnection) -> dict[str, list[CategoryRule]]:
    """Build the IN/OUT categorization rules from the current categories."""
    groups = {
        db_int(r["id"], "id"): db_str(r["kind"], "kind")
        for r in c.execute(
            "SELECT g.id, t.type AS kind FROM category_groups g"
            " JOIN category_group_types t ON t.id=g.type_id",
        )
    }
    cats: list[CategoryDefinition] = [
        CategoryDefinition(
            id=db_int(r["id"], "id"),
            name=db_str(r["name"], "name"),
            keywords=db_optional_str(r["keywords"], "keywords"),
            group_id=db_int(r["group_id"], "group_id"),
        )
        for r in c.execute("SELECT id, name, keywords, group_id FROM categories ORDER BY sort")
    ]
    return build_rules(cats, groups)


def existing_hash_counts(c: DatabaseConnection, account_id: int) -> dict[str, int]:
    """
    Hash → count of matching transactions on ``account_id``. Dedup is scoped.

    per account so the same date/amount/description legitimately occurring on two.
    different accounts is not collapsed away.
    """
    return {
        db_str(r["hash"], "hash"): db_int(r["n"], "n")
        for r in c.execute(
            "SELECT hash, COUNT(*) n FROM transactions WHERE account_id=? GROUP BY hash",
            (account_id,),
        )
    }


def dedup_text(description: str) -> str:
    """
    Handle The bank's own wording drifts between pulls — a pending operation can gain.

    or lose punctuation once it posts, and one character of drift is enough to.
    slip past an exact-text key. Case, punctuation and extra whitespace are
    cosmetic; only the letters and digits identify the operation.
    """
    kept = "".join(ch if ch.isalnum() else " " for ch in str(description or "").lower())
    return " ".join(kept.split())


def historical_day_counts(
    c: DatabaseConnection,
    uid: int,
    sources: tuple[TransactionSource, ...] = (
        TransactionSource.WORKBOOK,
        TransactionSource.IMPORT,
        TransactionSource.SYNC,
        TransactionSource.SHEETS,
    ),
) -> dict[tuple[str, int, str, str], int]:
    """
    ``(day, amount, normalized description) -> count`` over every transaction.

    the user got from a statement-shaped source, across all accounts. The.
    per-account hash cannot see the same bank operation arriving a second time
    through another door — a workbook over a synced ledger, or one connection
    pulling overlapping feeds — because the copies land on different accounts
    or carry different times. By calendar day and without the account, the
    copies collide. Manual entries and transfer legs are left out: they are
    the user's own words, not a bank's, and must never shadow a feed.
    ``sheets`` is the retired template importer's label — those rows are still
    in the wild and are statement-shaped all the same.
    """
    counts: dict[tuple[str, int, str, str], int] = {}
    for r in c.execute(
        "SELECT substr(t.date, 1, 10) AS day, t.amount, t.currency, t.description, COUNT(*) n"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " WHERE a.user_id=? AND t.source IN (SELECT value FROM json_each(?))"
        " GROUP BY day, t.amount, t.currency, t.description",
        (uid, json.dumps(sources)),
    ):
        key = (
            db_str(r["day"], "day"),
            db_int(r["amount"], "amount"),
            normalize(db_str(r["currency"], "currency")),
            dedup_text(db_str(r["description"], "description")),
        )
        counts[key] = counts.get(key, 0) + db_int(r["n"], "n")
    return counts


def drop_already_present(
    rows: Iterable[SyncRow],
    counts: Mapping[tuple[str, int, str, str], int],
) -> tuple[list[SyncRow], int]:
    """
    Drop rows the ledger already holds according to ``counts``, counting.

    repeats: two genuinely identical operations in one batch survive as long.
    as the ledger holds fewer copies than the batch carries. Returns
    ``(kept, dropped)``.
    """
    seen: dict[tuple[str, int, str, str], int] = {}
    kept: list[SyncRow] = []
    dropped = 0
    for row in rows:
        key = (
            row.date[:10],
            row.amount,
            normalize(row.currency),
            dedup_text(row.description),
        )
        n = seen.get(key, 0)
        seen[key] = n + 1
        if n < counts.get(key, 0):
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def commit_rows(
    c: DatabaseConnection,
    account_id: int,
    rows: Iterable[SyncRow],
    source: TransactionSource,
    batch_id: int | None = None,
) -> tuple[int, int]:
    """
    Insert ``rows`` (dicts with date/amount/description/bank_category/mcc and.

    an optional category_id) onto ``account_id``, skipping any whose hash is.
    already present on that account or repeats within this batch. Does not commit
    — the caller owns the transaction. Returns ``(inserted, skipped)``.
    """
    existing = existing_hash_counts(c, account_id)
    held = account_currency(c, account_id)
    reporting_currency = base_currency_of_account(c, account_id)
    seen: dict[str, int] = {}
    inserted = skipped = 0
    for r in rows:
        named = normalize(r.currency, "")
        currency = validate_currency(named) if named else held
        h = tx_hash(account_id, r.date, r.amount, r.description, currency)
        n_batch = seen.get(h, 0)
        seen[h] = n_batch + 1
        if n_batch < existing.get(h, 0):
            skipped += 1
            continue
        c.execute(
            INSERT_SQL,
            (
                r.date,
                r.amount,
                currency,
                to_base(c, r.amount, currency, reporting_currency, r.date),
                r.description,
                r.bank_category,
                r.mcc,
                r.category_id,
                account_id,
                batch_id,
                h,
                source,
            ),
        )
        inserted += 1
    validate_account_valuations(c, [account_id])
    return inserted, skipped


def categorize_rows(
    rows: list[SyncRow],
    rules: Mapping[str, list[CategoryRule]],
) -> list[SyncRow]:
    """Fill ``category_id`` on each row in place using the given rules."""
    for r in rows:
        r.category_id = categorize(r.description, r.amount, rules)
    return rows
