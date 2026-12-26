# Copyright (c) 2026
"""
Shared ingestion pipeline: turn parsed statement rows into transactions.

Legacy imports use exact hash counts. Manual bank windows compare statement
multiplicity once, after routing. Both paths recompute hashes locally.
"""

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from monori.server.app.connectors.bank_links import tbank_operation_stamp
from monori.server.app.connectors.base import SyncRow
from monori.server.app.db import begin_write
from monori.server.app.db_records import db_int, db_optional_str, db_str, row_optional_int
from monori.server.app.db_types import DatabaseConnection, DatabaseRow
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import (
    CategoryDefinition,
    CategoryRule,
    ImportRow,
    build_rules,
    categorize,
    masked_card,
    tx_hash,
)
from monori.server.app.recurring_reconciliation import pending_occurrences, take_occurrence
from monori.server.app.rules import Engine, Facts, load_engine

INSERT_SQL = """
INSERT INTO transactions
   (date, amount, description, bank_category, mcc, category_id, account_id,
    batch_id, hash, source, bank_operation, currency, card, comment, import_account_id, import_hash)
   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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


def existing_hash_counts(
    c: DatabaseConnection,
    account_id: int,
    candidates: set[str] | None = None,
    *,
    reconcile: bool = True,
) -> dict[str, int]:
    """
    Count current and original keys once each, reserving synthetic rows for reconciliation.
    """
    if candidates is not None:
        keys = json.dumps(sorted(candidates))
        rows = c.execute(
            """
            SELECT hash, COUNT(*) n FROM (
                SELECT hash FROM transactions WHERE account_id=?
                AND hash IN (SELECT value FROM json_each(?))
                AND NOT (? AND source='recurring' AND id IN
                    (SELECT transaction_id FROM recurring_occurrences
                     WHERE transaction_id IS NOT NULL))
                UNION ALL
                SELECT import_hash AS hash FROM transactions
                WHERE import_account_id=? AND import_hash<>hash
                AND import_hash IN (SELECT value FROM json_each(?))
            ) AS identities GROUP BY hash
            """,
            (account_id, keys, reconcile, account_id, keys),
        )
    else:
        rows = c.execute(
            """
            SELECT hash, COUNT(*) n FROM (
                SELECT hash FROM transactions WHERE account_id=?
                AND NOT (? AND source='recurring' AND id IN
                    (SELECT transaction_id FROM recurring_occurrences
                     WHERE transaction_id IS NOT NULL))
                UNION ALL
                SELECT import_hash AS hash FROM transactions
                WHERE import_account_id=? AND import_hash IS NOT NULL AND import_hash<>hash
            ) AS identities GROUP BY hash
            """,
            (account_id, reconcile, account_id),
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


@dataclass(slots=True)
class PeriodDelta:
    """A routed slice whose previous occurrences have already been discounted."""

    rows: list[SyncRow]
    skipped: int


type _Occurrence = tuple[int, bool, str, int, str]
type _Routed = list[tuple[int, SyncRow]]


def _match_destination(
    pending: _Routed, counts: Counter[_Occurrence], *, normalized: bool
) -> _Routed:
    """Consume matches on the same destination before considering changed card bindings."""
    unmatched = []
    for target, row in pending:
        stamp = row.date[:10] if normalized else row.date
        text = dedup_text(row.description) if normalized else row.description
        for known in (True, False):
            key = (target, known, stamp, row.amount, text)
            if counts[key]:
                counts[key] -= 1
                break
        else:
            unmatched.append((target, row))
    return unmatched


def _bank_id(row: SyncRow) -> str | None:
    """
    Pay history tokens identify navigation state, not operations.
    """
    ref = row.bank_operation
    return None if ref and ref.startswith("yandex_pay:history:") else ref


def _posting_end(days: list[str]) -> str:
    """Include legacy T-Bank rows stored under the next day's posting heading."""
    end = date.fromisoformat(max(days))
    return (end + timedelta(days=1)).isoformat() if end < date.max else end.isoformat()


def _existing_operations(
    c: DatabaseConnection, pending: _Routed, *, uid: int, cid: int, source_id: int
) -> tuple[set[str], Counter[_Occurrence], Counter[_Occurrence], Counter[_Occurrence]]:
    """
    Reserve known bank identities before comparing anonymous occurrences.
    """
    days = [row.date[:10] for _, row in pending]
    incoming = {_bank_id(row) for _, row in pending}
    destinations = {(target, _bank_id(row)) for target, row in pending}
    shifted: Counter[_Occurrence] = Counter()
    reserved: Counter[_Occurrence] = Counter()
    linked: set[str] = set()
    exact: Counter[_Occurrence] = Counter()
    for r in c.execute(
        """
        SELECT t.account_id, t.date, t.amount, t.description, s.account_id AS origin,
               t.bank_operation, COUNT(*) AS n
        FROM transactions t
        JOIN accounts a ON a.id=t.account_id
        LEFT JOIN sync_receipt_batches b ON b.batch_id=t.batch_id
        LEFT JOIN sync_receipts s ON s.attempt_id=b.attempt_id
        WHERE a.user_id=? AND substr(t.date,1,10) BETWEEN ? AND ?
          AND t.source IN ('sync','import','workbook','sheets')
          AND (s.attempt_id IS NULL OR (s.user_id=? AND s.connection_id=? AND s.account_id=?))
        GROUP BY t.account_id, t.date, t.amount, t.description, s.account_id, t.bank_operation
        """,
        (uid, min(days), _posting_end(days), uid, cid, source_id),
    ):
        counts = exact
        reference = db_optional_str(r["bank_operation"])
        if (
            reference is not None
            and r["origin"] is not None
            and not reference.startswith("yandex_pay:history:")
        ):
            if reference in incoming:
                linked.add(reference)
                continue
            counts = reserved
        target = db_int(r["account_id"])
        stamp, amount, text = db_str(r["date"]), db_int(r["amount"]), db_str(r["description"])
        corrected = tbank_operation_stamp(stamp, reference)
        if corrected != stamp and (target, reference) in destinations and reference:
            linked.add(reference)
            continue
        if corrected[:10] != stamp[:10]:
            counts = shifted
            stamp = corrected
        counts[target, r["origin"] is not None, stamp, amount, text] += db_int(r["n"])
    return linked, exact, reserved, shifted


def _compatible_card_ref(row: SyncRow, ref: str | None, linked: set[str]) -> bool:
    """Prefer a stable bank identity over a day-level fingerprint."""
    incoming = _bank_id(row)
    if incoming in linked:
        return incoming == ref
    return not incoming or not ref or ref.startswith("yandex_pay:history:") or incoming == ref


_DetailKey = tuple[int, str, int, str]


@dataclass(frozen=True)
class _StoredDetail:
    identity: int
    stamp: str
    card: str
    ref: str | None
    currency: str
    default: str


def _compatible_detail(row: SyncRow, stored: _StoredDetail, linked: set[str]) -> bool:
    if (row.currency or stored.default) != stored.currency:
        return False
    if not _compatible_card_ref(row, stored.ref, linked):
        return False
    card = masked_card(row.card)
    if card and stored.card and card != masked_card(stored.card):
        return False
    times = {row.date[11:19], stored.stamp[11:19]} - {"", "00:00:00"}
    return len(times) <= 1


def _unique_pairs(
    rows: list[SyncRow], stored: list[_StoredDetail], linked: set[str]
) -> list[tuple[SyncRow, _StoredDetail]]:
    """Require a unique match in both directions, independent of feed order."""
    counts: Counter[int] = Counter()
    pairs: list[tuple[SyncRow, _StoredDetail]] = []
    for row in rows:
        options = [item for item in stored if _compatible_detail(row, item, linked)]
        counts.update(item.identity for item in options)
        if len(options) == 1:
            pairs.append((row, options[0]))
    return [(row, item) for row, item in pairs if counts[item.identity] == 1]


def fill_missing_details(
    c: DatabaseConnection, pending: _Routed, linked: set[str], *, source: tuple[int, int, int]
) -> None:
    """Use the period dedup fingerprint, but never infer details across accounts or ties."""
    uid, cid, source_id = source
    candidates: dict[_DetailKey, list[SyncRow]] = {}
    for target, row in pending:
        key = (target, row.date[:10], row.amount, dedup_text(row.description))
        candidates.setdefault(key, []).append(row)
    days = [row.date[:10] for _, row in pending if masked_card(row.card) or row.bank_operation]
    if not days:
        return
    frequencies = Counter(row.bank_operation for _, row in pending if row.bank_operation)
    matches: dict[_DetailKey, list[_StoredDetail]] = {}
    for record in c.execute(
        """
        SELECT t.id, t.account_id, t.date, t.amount, t.description, t.card, t.bank_operation,
               t.currency, a.currency AS account_currency
        FROM transactions t
        JOIN accounts a ON a.id=t.account_id
        LEFT JOIN import_batches i ON i.id=t.batch_id
        LEFT JOIN sync_receipt_batches b ON b.batch_id=t.batch_id
        LEFT JOIN sync_receipts s ON s.attempt_id=b.attempt_id
        WHERE a.user_id=? AND substr(t.date,1,10) BETWEEN ? AND ?
          AND t.source IN ('sync','import','workbook','sheets')
          AND (i.connection_id IS NULL OR i.connection_id=?)
          AND (s.attempt_id IS NULL OR (s.user_id=? AND s.connection_id=? AND s.account_id=?))
        """,
        (uid, min(days), _posting_end(days), cid, uid, cid, source_id),
    ):
        ref = db_optional_str(record["bank_operation"])
        if ref:
            frequencies[ref] += 1
        stamp = tbank_operation_stamp(db_str(record["date"]), ref)
        key = (
            db_int(record["account_id"]),
            stamp[:10],
            db_int(record["amount"]),
            dedup_text(db_str(record["description"])),
        )
        if key not in candidates:
            continue
        default = db_str(record["account_currency"])
        matches.setdefault(key, []).append(
            _StoredDetail(
                db_int(record["id"]),
                stamp,
                db_str(record["card"]),
                ref,
                db_optional_str(record["currency"]) or default,
                default,
            )
        )
    pairs = [
        pair
        for key, stored in matches.items()
        for pair in _unique_pairs(candidates[key], stored, linked)
    ]
    _apply_missing_details(c, pairs, frequencies)


def _apply_missing_details(
    c: DatabaseConnection, pairs: list[tuple[SyncRow, _StoredDetail]], frequencies: Counter[str]
) -> None:
    """Only attach references unique across the incoming and stored rows."""
    updates: dict[str, list[int]] = {}
    links: list[tuple[str, int]] = []
    for candidate, stored in pairs:
        card = masked_card(candidate.card)
        if card and not stored.card:
            updates.setdefault(card, []).append(stored.identity)
        link = candidate.bank_operation
        if link and not stored.ref and frequencies[link] == 1:
            links.append((link, stored.identity))
    if links:
        c.executemany(
            "UPDATE transactions SET bank_operation=? WHERE id=? AND bank_operation IS NULL", links
        )
    for card, ids in updates.items():
        c.execute(
            "UPDATE transactions SET card=? WHERE card='' "
            "AND id IN (SELECT value FROM json_each(?))",
            (card, json.dumps(ids)),
        )


def period_deltas(
    c: DatabaseConnection, routed: dict[int, list[SyncRow]], *, uid: int, cid: int, source_id: int
) -> dict[int, PeriodDelta]:
    """
    Reserve exact matches first. Known source rows follow changes in card routing.
    """
    pending = [(target, row) for target, rows in routed.items() for row in rows]
    deltas = {target: PeriodDelta([], len(rows)) for target, rows in routed.items()}
    if not pending:
        return deltas
    linked, exact, reserved, shifted = _existing_operations(
        c, pending, uid=uid, cid=cid, source_id=source_id
    )
    fill_missing_details(c, pending, linked, source=(uid, cid, source_id))
    explicit = [(t, r) for t, r in pending if _bank_id(r) and _bank_id(r) not in linked]
    anonymous = [(t, r) for t, r in pending if not _bank_id(r)]
    anonymous = _match_destination(anonymous, shifted, normalized=False)
    unmatched = _discount(anonymous, reserved)
    for target, row in _discount(explicit + unmatched, exact):
        deltas[target].rows.append(row)
        deltas[target].skipped -= 1
    return deltas


def _discount(pending: _Routed, exact: Counter[_Occurrence]) -> _Routed:
    """
    Consume each stored occurrence at most once within its eligible pool.
    """
    pending = _match_destination(pending, exact, normalized=False)
    normalized: Counter[_Occurrence] = Counter()
    for (target, known, stamp, amount, text), n in exact.items():
        normalized[target, known, stamp[:10], amount, dedup_text(text)] += n
    pending = _match_destination(pending, normalized, normalized=True)
    remaining: Counter[tuple[str, int, str]] = Counter()
    for (_, known, day, amount, text), n in normalized.items():
        if known:
            remaining[day, amount, text] += n
    unmatched: _Routed = []
    for target, row in pending:
        fingerprint = (row.date[:10], row.amount, dedup_text(row.description))
        if remaining[fingerprint]:
            remaining[fingerprint] -= 1
        else:
            unmatched.append((target, row))
    return unmatched


def predict_action(
    rules: Engine, row: ImportRow | SyncRow, account_id: int | None, source: TransactionSource
) -> tuple[int | None, str]:
    """Use the winning action as a unit. A losing rule never supplies a comment."""
    facts = Facts(
        row.description, row.amount, row.date, row.bank_category, row.mcc, account_id, source
    )
    return rules.action(facts)


def _store_transaction(
    c: DatabaseConnection, values: tuple[str | int | None, ...], occurrence: DatabaseRow | None
) -> None:
    """
    Retain the synthetic ID or attach a newly inserted payment to a reminder.
    """
    if occurrence is not None and occurrence["transaction_id"] is not None:
        c.execute(
            """
            UPDATE transactions SET date=?, amount=?, description=?, bank_category=?, mcc=?,
                category_id=COALESCE(?, category_id), account_id=?, batch_id=?, hash=?, source=?,
                bank_operation=?, currency=?, card=?, comment=COALESCE(NULLIF(?, ''), comment),
                import_account_id=?, import_hash=?
            WHERE id=?
            """,
            (*values, occurrence["transaction_id"]),
        )
        return
    cursor = c.execute(INSERT_SQL, values)
    if occurrence is not None:
        c.execute(
            "UPDATE recurring_occurrences SET transaction_id=? WHERE recurring_id=? AND due_date=?",
            (cursor.lastrowid, occurrence["recurring_id"], occurrence["due_date"]),
        )


def commit_rows(
    c: DatabaseConnection,
    account_id: int,
    rows: Iterable[SyncRow | ImportRow] | PeriodDelta,
    source: TransactionSource,
    batch_id: int | None = None,
) -> tuple[int, int]:
    """
    Apply one multiplicity discount in the caller's transaction.

    Import actions have already been reviewed and checked under the write lock.
    """
    reconcile = source in (TransactionSource.IMPORT, TransactionSource.SYNC)
    if reconcile:
        begin_write(c)
        pending = pending_occurrences(c, account_id)
    else:
        pending = {}
    if isinstance(rows, PeriodDelta):
        skipped = rows.skipped
        rows = rows.rows
        existing: dict[str, int] = {}
    else:
        skipped = 0
        rows = list(rows)
        existing = existing_hash_counts(
            c,
            account_id,
            {tx_hash(account_id, r.date, r.amount, r.description) for r in rows},
            reconcile=reconcile,
        )
    seen: dict[str, int] = {}
    inserted = 0
    rules = None
    if source == TransactionSource.SYNC:
        owner = c.execute("SELECT user_id FROM accounts WHERE id=?", (account_id,)).fetchone()
        if owner and owner["user_id"] is not None:
            rules = load_engine(c, db_int(owner["user_id"], "user_id"))
    for r in rows:
        h = tx_hash(account_id, r.date, r.amount, r.description)
        n_batch = seen.get(h, 0)
        seen[h] = n_batch + 1
        if n_batch < existing.get(h, 0):
            skipped += 1
            continue
        comment = r.comment if isinstance(r, ImportRow) else ""
        if rules:
            r.category_id, comment = predict_action(rules, r, account_id, source)
        occurrence = take_occurrence(pending, r)
        category_id = r.category_id
        if category_id is None and occurrence is not None:
            category_id = row_optional_int(occurrence, "category_id")
        _store_transaction(
            c,
            (
                r.date,
                r.amount,
                r.description,
                r.bank_category,
                r.mcc,
                category_id,
                account_id,
                batch_id,
                h,
                source,
                r.bank_operation
                if isinstance(r, SyncRow) and source == TransactionSource.SYNC
                else None,
                r.currency,
                masked_card(r.card),
                comment,
                account_id if source == TransactionSource.IMPORT else None,
                h if source == TransactionSource.IMPORT else None,
            ),
            occurrence,
        )
        inserted += 1
    return inserted, skipped


def categorize_rows(
    rows: list[SyncRow],
    rules: Mapping[str, list[CategoryRule]],
) -> list[SyncRow]:
    """Fill ``category_id`` on each row in place using the given rules."""
    for r in rows:
        r.category_id = categorize(r.description, r.amount, rules)
    return rows
