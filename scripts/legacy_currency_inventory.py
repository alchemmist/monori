# Copyright (c) 2026
"""
Count legacy transaction and current account currency labels without changing the ledger.
"""

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from itertools import groupby
from operator import itemgetter
from pathlib import Path

import psycopg

from monori.server.app.currencies import CURRENCIES, is_known, normalize

EVIDENCE = """
    SELECT t.currency, a.currency, a.id IS NULL, COUNT(*)
    FROM transactions AS t LEFT JOIN accounts AS a ON a.id = t.account_id
    GROUP BY t.currency, a.currency, a.id IS NULL
"""

IMPORT_IDENTITIES = """
    SELECT t.account_id, t.hash, t.currency, a.currency,
           CASE WHEN t.import_hash IS NOT NULL AND t.import_account_id IS NULL
                THEN 'detached' ELSE 'current' END
    FROM transactions AS t LEFT JOIN accounts AS a ON a.id = t.account_id
    UNION ALL
    SELECT t.import_account_id, t.import_hash, t.currency, a.currency,
           CASE WHEN t.account_id <> t.import_account_id THEN 'moved' ELSE 'edited' END
    FROM transactions AS t LEFT JOIN accounts AS a ON a.id = t.account_id
    WHERE t.import_account_id IS NOT NULL AND t.import_hash <> t.hash
    ORDER BY 1, 2
"""


def _identity_counts(
    rows: Iterable[tuple[int, str, str | None, str | None, str]],
) -> dict[str, int]:
    """Partition existing_hash_counts occurrences by known code, one legacy key at a time."""
    counts = {
        "transactions": 0,
        "additional_originals": 0,
        "detached_originals": 0,
        "moved_blank_originals": 0,
        "legacy_keys": 0,
        "currency_keys": 0,
        "mixed_keys": 0,
        "unresolved_occurrences": 0,
    }
    for _, occurrences in groupby(rows, key=itemgetter(0, 1)):
        codes: set[str] = set()
        for _, _, transaction, account, kind in occurrences:
            label, code = currency_resolution(transaction, account)
            if kind in {"moved", "edited"}:
                counts["additional_originals"] += 1
                if kind == "moved" and not label.startswith("explicit/"):
                    counts["moved_blank_originals"] += 1
            else:
                counts["transactions"] += 1
                counts["detached_originals"] += kind == "detached"
            if code in CURRENCIES:
                codes.add(code)
            else:
                counts["unresolved_occurrences"] += 1
        counts["legacy_keys"] += 1
        counts["currency_keys"] += len(codes)
        counts["mixed_keys"] += len(codes) > 1
    return counts


def _label(code: str | None) -> str:
    if code is None:
        return "missing"
    if not code.strip():
        return "blank"
    if code == "RUB":
        return "rub"
    if code in CURRENCIES:
        return "foreign"
    return "noncanonical" if is_known(code) else "unknown"


def validate_labels(*labels: str | None) -> None:
    """Reject non-text storage before a zero-length BLOB can look like a blank label."""
    if any(code is not None and not isinstance(code, str) for code in labels):
        msg = "Expected text currency labels"
        raise ValueError(msg)


def currency_resolution(transaction: str | None, account: str | None) -> tuple[str, str]:
    """Return the inventory label and candidate code without defaulting to RUB."""
    validate_labels(transaction, account)
    if explicit := normalize(transaction, ""):
        return f"explicit/{_label(transaction)}", explicit
    inferred = normalize(account, "")
    if inferred in CURRENCIES:
        return f"inferred/{_label(account)}", inferred
    return "unresolved", ""


def _counts(
    rows: Iterable[tuple[str | None, str | None, bool, int]],
) -> dict[str, int | Counter[str]]:
    pairs: Counter[str] = Counter()
    conflicts: Counter[str] = Counter()
    resolution: Counter[str] = Counter()
    for transaction, account, orphan, count in rows:
        label, _ = currency_resolution(transaction, account)
        transaction_label = _label(transaction)
        account_label = "no_account" if orphan else _label(account)
        pair = f"{transaction_label}/{account_label}"
        pairs[pair] += count
        resolution[label] += count
        if transaction != account and (transaction or "").strip() and (account or "").strip():
            conflicts[pair] += count
    return {
        "transactions": pairs.total(),
        "pairs": pairs,
        "conflicts": conflicts,
        "resolution": resolution,
    }


@contextmanager
def read_only_ledger(
    parser: argparse.ArgumentParser, failure: str
) -> Iterator[sqlite3.Connection | psycopg.Connection]:
    """Require exactly one explicit target and suppress database diagnostics."""
    path = os.environ.get("MONORI_DB")
    url = os.environ.get("MONORI_DATABASE_URL", "").strip()
    try:
        if path and not url:
            uri = Path(path).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as sqlite:
                yield sqlite
        elif url and not path:
            with closing(psycopg.connect(url)) as postgres:
                postgres.read_only = True
                yield postgres
        else:
            parser.error("Set exactly one of MONORI_DATABASE_URL and MONORI_DB")
    except (sqlite3.Error, psycopg.Error, OSError, TypeError, ValueError):
        parser.error(failure)


def main() -> None:
    """
    Require exactly one explicit database and emit only counts, never database diagnostics.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--import-identities",
        action="store_true",
        help="count exact statement keys spanning multiple currencies (schema 0045 or later)",
    )
    args = parser.parse_args()
    query = IMPORT_IDENTITIES if args.import_identities else EVIDENCE
    summarize = _identity_counts if args.import_identities else _counts
    failure = "Cannot read currency evidence; check database access and schema"
    with read_only_ledger(parser, failure) as connection:
        if isinstance(connection, sqlite3.Connection):
            report = summarize(connection.execute(query))
        else:
            with connection.cursor(name="currency_inventory") as cursor:
                cursor.execute(query)
                report = summarize(cursor)
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
