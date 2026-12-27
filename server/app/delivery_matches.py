# Copyright (c) 2026
"""Reserve exact statement identities before matching historical occurrences."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from monori.server.app.connectors.bank_links import tbank_operation_stamp
from monori.server.app.connectors.base import SyncRow
from monori.server.app.db_records import db_int, db_optional_str, db_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.domain_types import TransactionSource


def existing_hash_counts(
    c: DatabaseConnection, account_id: int, candidates: set[str] | None = None
) -> dict[str, int]:
    """Count both current and original keys, once per transaction per key."""
    if candidates is not None:
        keys = json.dumps(sorted(candidates))
        rows = c.execute(
            """
            SELECT hash, COUNT(*) n FROM (
                SELECT hash FROM transactions WHERE account_id=?
                AND hash IN (SELECT value FROM json_each(?))
                UNION ALL
                SELECT import_hash AS hash FROM transactions
                WHERE import_account_id=? AND import_hash<>hash
                AND import_hash IN (SELECT value FROM json_each(?))
            ) AS identities GROUP BY hash
            """,
            (account_id, keys, account_id, keys),
        )
    else:
        rows = c.execute(
            """
            SELECT hash, COUNT(*) n FROM (
                SELECT hash FROM transactions WHERE account_id=?
                UNION ALL
                SELECT import_hash AS hash FROM transactions
                WHERE import_account_id=? AND import_hash IS NOT NULL AND import_hash<>hash
            ) AS identities GROUP BY hash
            """,
            (account_id, account_id),
        )
    return {db_str(r["hash"], "hash"): db_int(r["n"], "n") for r in rows}


def dedup_text(description: str) -> str:
    """
    Handle The bank's own wording drifts between pulls — a pending operation can gain.

    or lose punctuation once it posts, and one character of drift is enough to.
    slip past an exact-text key. Case, punctuation and extra whitespace are
    cosmetic; only the letters and digits identify the operation.
    """
    kept = "".join(ch if ch.isalnum() else " " for ch in str(description or "").lower())
    return " ".join(kept.split())


def reserve_exact_rows(
    c: DatabaseConnection, uid: int, hashes: list[str], *, exclude_bank: str | None = None
) -> tuple[set[int], list[str]]:
    """Reserve stored identities before using the remaining ledger for fuzzy matches."""
    positions: dict[str, list[int]] = {}
    for index in reversed(range(len(hashes))):
        positions.setdefault(hashes[index], []).append(index)
    if not positions:
        return set(), []
    keys = json.dumps(list(positions))
    matched: set[int] = set()
    reserved: list[str] = []
    for row in c.execute(
        "SELECT t.id,t.hash,t.import_hash FROM transactions t"
        " JOIN accounts a ON a.id=t.account_id WHERE a.user_id=?"
        " AND (t.hash IN (SELECT value FROM json_each(?))"
        " OR t.import_hash IN (SELECT value FROM json_each(?)))"
        " AND NOT EXISTS (SELECT 1 FROM import_batches b"
        " JOIN bank_connections bc ON bc.id=b.connection_id"
        " WHERE b.id=t.batch_id AND bc.bank=?) ORDER BY t.id",
        (uid, keys, keys, exclude_bank),
    ):
        for column in ("hash", "import_hash"):
            candidates = positions.get(db_optional_str(row[column], column) or "")
            if candidates:
                matched.add(candidates.pop())
                reserved.append(str(db_int(row["id"], "id")))
                break
    return matched, reserved


@dataclass(frozen=True, slots=True)
class DeliveryScope:
    """Only a single destination can safely consume a mirrored feed."""

    account_id: int
    reserved: list[str]
    allow_mirror: bool
    workbook: bool = False


def historical_day_counts(
    c: DatabaseConnection,
    uid: int,
    sources: tuple[TransactionSource, ...] = (
        TransactionSource.WORKBOOK,
        TransactionSource.IMPORT,
        TransactionSource.SYNC,
        TransactionSource.SHEETS,
    ),
    *,
    exclude_bank: str | None = None,
    scope: DeliveryScope | None = None,
) -> dict[tuple[str, int, str], int]:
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
    in the wild and are statement-shaped all the same. Exclude only a known
    disjoint product by the original batch, not the current account binding.
    """
    counts: dict[tuple[str, int, str], int] = {}
    for r in c.execute(
        "SELECT t.date AS day, t.bank_operation, t.amount, t.description, COUNT(*) n"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " WHERE a.user_id=? AND t.source IN (SELECT value FROM json_each(?))"
        " AND NOT EXISTS (SELECT 1 FROM import_batches b"
        " JOIN bank_connections bc ON bc.id=b.connection_id"
        " WHERE b.id=t.batch_id AND bc.bank=?)"
        " AND CAST(t.id AS TEXT) NOT IN (SELECT value FROM json_each(?))"
        " AND (?=0 OR t.account_id=? OR (?=1 AND t.source='sync' AND EXISTS ("
        " SELECT 1 FROM accounts target WHERE target.id=? AND target.user_id=a.user_id"
        " AND target.currency=a.currency AND (?=1 OR (target.connection_id=a.connection_id"
        " AND target.bank_ref='' AND a.bank_ref='')))))"
        " GROUP BY day, t.bank_operation, t.amount, t.description",
        (
            uid,
            json.dumps(sources),
            exclude_bank,
            json.dumps(scope.reserved if scope else []),
            int(scope is not None),
            scope.account_id if scope else 0,
            int(scope.allow_mirror) if scope else 0,
            scope.account_id if scope else 0,
            int(scope.workbook) if scope else 0,
        ),
    ):
        key = (
            tbank_operation_stamp(db_str(r["day"], "day"), db_optional_str(r["bank_operation"]))[
                :10
            ],
            db_int(r["amount"], "amount"),
            dedup_text(db_str(r["description"], "description")),
        )
        counts[key] = counts.get(key, 0) + db_int(r["n"], "n")
    return counts


def drop_already_present(
    rows: Iterable[SyncRow],
    counts: Mapping[tuple[str, int, str], int],
) -> tuple[list[SyncRow], int]:
    """
    Drop rows the ledger already holds according to ``counts``, counting.

    repeats: two genuinely identical operations in one batch survive as long.
    as the ledger holds fewer copies than the batch carries. Returns
    ``(kept, dropped)``.
    """
    seen: dict[tuple[str, int, str], int] = {}
    kept: list[SyncRow] = []
    dropped = 0
    for row in rows:
        key = (row.date[:10], row.amount, dedup_text(row.description))
        n = seen.get(key, 0)
        seen[key] = n + 1
        if n < counts.get(key, 0):
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped
