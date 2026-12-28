# Copyright (c) 2026
"""One-off legacy refund migration using authoritative bank references, not guesses."""

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import monori_mfk
from pydantic import ConfigDict, Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.db import begin_write
from monori.server.app.db_records import row_int, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.importer import tx_hash
from monori.server.app.pg_runtime import Connection


@pydantic_dataclass(kw_only=True, config=ConfigDict(extra="forbid", strict=True))
class Operation:
    """Bank IDs from one account statement, paired with the ledger dedup key."""

    bank_id: str = Field(min_length=1)
    ledger_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    original_bank_id: str | None = Field(default=None, min_length=1)


@pydantic_dataclass(kw_only=True, config=ConfigDict(extra="forbid", strict=True))
class Statement:
    """Never resolve external IDs across accounts or owners."""

    user_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    operations: list[Operation]


def _resolve(c: DatabaseConnection, statement: Statement) -> dict[str, int]:
    """Only one-to-one mappings to unchanged ledger rows are safe."""
    ids = Counter(op.bank_id for op in statement.operations)
    hashes = Counter(op.ledger_hash for op in statement.operations)
    resolved: dict[str, int] = {}
    for op in statement.operations:
        if ids[op.bank_id] != 1 or hashes[op.ledger_hash] != 1:
            continue
        rows = c.execute(
            "SELECT t.id, t.date, t.amount, t.description FROM transactions t"
            " JOIN accounts a ON a.id=t.account_id"
            " WHERE a.user_id=? AND t.account_id=? AND t.hash=? LIMIT 2",
            (statement.user_id, statement.account_id, op.ledger_hash),
        ).fetchall()
        if len(rows) != 1:
            continue
        row = rows[0]
        current = tx_hash(
            statement.account_id,
            row_str(row, "date"),
            row_int(row, "amount"),
            row_str(row, "description"),
        )
        if current == op.ledger_hash:
            resolved[op.bank_id] = row_int(row, "id")
    return resolved


def plan(c: DatabaseConnection, statement: Statement) -> list[tuple[int, int]]:
    """Preserve existing links and categories. Reject an overbooked group as a whole."""
    refunds_by_id = {op.bank_id for op in statement.operations if op.original_bank_id is not None}
    if not refunds_by_id:
        return []
    resolved = _resolve(c, statement)
    debits: dict[int, int] = {}
    groups: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for op in statement.operations:
        if op.original_bank_id is None or op.original_bank_id in refunds_by_id:
            continue
        refund = resolved.get(op.bank_id)
        purchase = resolved.get(op.original_bank_id)
        if refund is None or purchase is None:
            continue
        row = c.execute(
            """
            SELECT r.amount, p.amount AS debit FROM transactions r JOIN transactions p ON p.id=?
            JOIN categories cat ON cat.id=r.category_id
            JOIN category_groups g ON g.id=cat.group_id
            JOIN category_group_types gt ON gt.id=g.type_id
            WHERE r.id=? AND g.user_id=? AND gt.transaction_sign=-1
            AND p.category_id=r.category_id AND r.amount>0 AND p.amount<0 AND p.date<=r.date
            AND p.transfer_id IS NULL AND r.transfer_id IS NULL
            AND p.source NOT IN ('adjustment','transfer')
            AND r.source NOT IN ('adjustment','transfer')
            AND NOT EXISTS (SELECT 1 FROM splits WHERE transaction_id IN (r.id,p.id))
            AND NOT EXISTS (SELECT 1 FROM refund_links WHERE refund_tx_id IN (r.id,p.id)
            OR original_tx_id=r.id)
            """,
            (purchase, refund, statement.user_id),
        ).fetchone()
        if row is not None:
            debits[purchase] = row_int(row, "debit")
            groups[purchase].append((refund, row_int(row, "amount")))
    return _links(c, groups, debits)


def _links(
    c: DatabaseConnection, groups: dict[int, list[tuple[int, int]]], debits: dict[int, int]
) -> list[tuple[int, int]]:
    links: list[tuple[int, int]] = []
    for purchase, refunds in groups.items():
        if _reserve(c, purchase, debits[purchase], refunds):
            links.extend((refund, purchase) for refund, _ in refunds)
    return links


def migrate(c: DatabaseConnection, statement: Statement, *, apply: bool = False) -> int:
    """Run on a dedicated connection; preview never writes or upgrades the schema."""
    if not apply:
        return len(plan(c, statement))
    with c:
        begin_write(c)
        links = plan(c, statement)
        c.executemany("INSERT INTO refund_links (refund_tx_id,original_tx_id) VALUES (?,?)", links)
    return len(links)


def main() -> None:
    """Read an operator-provided export and report counts only."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("statement", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        statement = TypeAdapter(Statement).validate_json(args.statement.read_bytes())
    except ValidationError:
        parser.error("Invalid statement or bank reference format")
    url = os.environ.get("MONORI_DATABASE_URL")
    db_path = os.environ.get("MONORI_DB")
    c: DatabaseConnection
    if url and not db_path:
        c = Connection(url)
    elif db_path and not url:
        mode = "rw" if args.apply else "ro"
        c = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=" + mode, uri=True)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
    else:
        parser.error("Set exactly one of MONORI_DATABASE_URL and MONORI_DB")
    with closing(c):
        count = migrate(c, statement, apply=args.apply)
    sys.stdout.write(f"{'Linked' if args.apply else 'Would link'}: {count}\n")


def _reserve(
    c: DatabaseConnection, purchase: int, debit: int, refunds: list[tuple[int, int]]
) -> bool:

    linked = [
        row_int(row, "credit")
        for row in c.execute(
            """
            SELECT r.amount AS credit FROM refund_links l
            JOIN transactions r ON r.id=l.refund_tx_id WHERE l.original_tx_id=?
            """,
            (purchase,),
        )
    ]
    request = {
        "reserve": {
            "purchases": [(purchase, debit, linked)],
            "requests": [(amount, [purchase]) for _, amount in refunds],
        }
    }
    result = json.loads(monori_mfk.calculate(json.dumps(request)))
    if "error" in result:
        reason = result["error"]["code"]
    elif result["value"]["targets"] != [purchase] * len(refunds):
        reason = "insufficient_capacity"
    else:
        return True
    sys.stderr.write(f"Skipped refund group {purchase}: {reason}\n")

    return False


if __name__ == "__main__":
    main()
