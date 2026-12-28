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
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import psycopg

from monori.server.app.currencies import CURRENCIES, is_known

EVIDENCE = """
    SELECT t.currency, a.currency, a.id IS NULL, COUNT(*)
    FROM transactions AS t LEFT JOIN accounts AS a ON a.id = t.account_id
    GROUP BY t.currency, a.currency, a.id IS NULL
"""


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


def _counts(
    rows: Iterable[tuple[str | None, str | None, bool, int]],
) -> dict[str, int | Counter[str]]:
    pairs: Counter[str] = Counter()
    conflicts: Counter[str] = Counter()
    resolution: Counter[str] = Counter()
    for transaction, account, orphan, count in rows:
        transaction_label = _label(transaction)
        account_label = "no_account" if orphan else _label(account)
        pair = f"{transaction_label}/{account_label}"
        pairs[pair] += count
        if (transaction or "").strip():
            resolution[f"explicit/{transaction_label}"] += count
            if transaction != account and (account or "").strip():
                conflicts[pair] += count
        elif is_known(account):
            resolution[f"inferred/{account_label}"] += count
        else:
            resolution["unresolved"] += count
    return {
        "transactions": pairs.total(),
        "pairs": pairs,
        "conflicts": conflicts,
        "resolution": resolution,
    }


def main() -> None:
    """
    Require exactly one explicit database and emit only counts, never database diagnostics.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    path = os.environ.get("MONORI_DB")
    url = os.environ.get("MONORI_DATABASE_URL", "").strip()
    try:
        if path and not url:
            uri = Path(path).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as sqlite:
                report = _counts(sqlite.execute(EVIDENCE))
        elif url and not path:
            with closing(psycopg.connect(url)) as postgres:
                postgres.read_only = True
                with postgres.cursor(name="currency_inventory") as cursor:
                    cursor.execute(EVIDENCE)
                    report = _counts(cursor)
        else:
            parser.error("Set exactly one of MONORI_DATABASE_URL and MONORI_DB")
    except (sqlite3.Error, psycopg.Error, OSError, ValueError):
        parser.error("Cannot read currency evidence; check database access and schema")
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
