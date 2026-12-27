# Copyright (c) 2026
"""Produce static demo JSON from a fresh private cluster, never from a saved user."""

import argparse
import json
import secrets
import sys
from contextlib import closing
from dataclasses import fields, replace
from datetime import date
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from psycopg.conninfo import make_conninfo
from pydantic import TypeAdapter

from monori.server.app.deps import snapshot
from monori.server.app.ledger_models import (
    AccountResponse,
    BudgetResponse,
    CategoryResponse,
    GroupResponse,
    SnapshotResponse,
    SplitResponse,
    TransactionResponse,
)
from monori.server.app.pg_runtime import Connection
from monori.server.app.transfer_service import TransferResponse
from monori.server.fixtures.postgres import (
    RefusedError,
    _cluster,
    _create,
    _verify_schema,
    _verify_target,
)
from monori.server.fixtures.story import DEFAULT_SEED, REFERENCE_DATE, Story, generate

_SCHEMA = TypeAdapter(SnapshotResponse)


def _check_shape() -> None:
    """Require public-data review for every new production field, even optional ones."""
    for model, allowed in (
        (
            SnapshotResponse,
            (
                "accounts groups categories transactions transactions_total "
                "transfers budgets connections"
            ),
        ),
        (
            AccountResponse,
            (
                "id name type icon color icon_image currency sort archived off_budget "
                "opening_balance opening_date connection_id bank_ref card_tails"
            ),
        ),
        (GroupResponse, "id name sort kind"),
        (
            CategoryResponse,
            "id name group_id keywords sort archived goal_target goal_status goal_target_date",
        ),
        (
            TransactionResponse,
            (
                "id date amount description bank_category mcc category_id account_id "
                "transfer_id comment source hidden splits refund_of_id refund_part_id "
                "refund_ids refund_amounts currency card bank_url"
            ),
        ),
        (BudgetResponse, "category_id year month amount"),
        (TransferResponse, "id out_tx_id in_tx_id origin note created_at"),
        (SplitResponse, "id uid category_id amount comment"),
    ):
        if {f.name for f in fields(model)} != set(allowed.split()):
            msg = f"Unreviewed public fields on {model.__name__}"
            raise RefusedError(msg)


def _clean(tx: TransactionResponse, transfers: dict[str, str]) -> TransactionResponse:
    if tx.hidden or tx.bank_url or tx.refund_part_id:
        msg = "Hidden, bank-linked or part-refund transaction in demo"
        raise RefusedError(msg)
    parts = [
        replace(part, uid=str(uuid5(NAMESPACE_URL, f"monori:demo:split:{part.id}")))
        for part in tx.splits
    ]
    return replace(
        tx, card="", splits=parts, transfer_id=transfers[tx.transfer_id] if tx.transfer_id else None
    )


def _normalize(data: SnapshotResponse) -> SnapshotResponse:
    _check_shape()
    if (
        data.connections
        or len(data.transactions) != data.transactions_total
        or any(
            a.bank_ref or a.card_tails or a.connection_id is not None or a.icon_image
            for a in data.accounts
        )
    ):
        msg = "Incomplete or connected ledger cannot be exported"
        raise RefusedError(msg)
    transfers = {t.id: f"demo-{t.out_tx_id}-{t.in_tx_id}" for t in data.transfers}
    ordered = sorted(data.transfers, key=lambda t: (t.created_at, t.out_tx_id), reverse=True)
    return replace(
        data,
        transactions=[_clean(tx, transfers) for tx in data.transactions],
        transfers=[replace(t, id=transfers[t.id]) for t in ordered],
    )


def _render(story: Story, data: SnapshotResponse) -> bytes:
    public = _SCHEMA.dump_python(_normalize(data), mode="json", by_alias=True)
    payload = {
        "version": story.version,
        "asOf": story.as_of.isoformat(),
        "fingerprint": story.fingerprint(),
        "snapshot": public,
    }
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def _migrate_empty(db: Connection) -> None:
    if db.execute(
        "SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace LIMIT 1"
    ).fetchone():
        msg = "Public export requires an empty disposable cluster"
        raise RefusedError(msg)
    db.execute("SET LOCAL search_path = public")
    root = Path(__file__).resolve().parents[1] / "postgres"
    for migration in sorted(root.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        db.raw.execute(migration.read_text())
        if migration.name.startswith("0021_"):
            db.execute("INSERT INTO alembic_version VALUES ('0021')")
    db.execute("SET LOCAL search_path = pg_catalog, public")
    _verify_schema(db)


def build(as_of: date = REFERENCE_DATE, seed: int = DEFAULT_SEED) -> bytes:
    """Use only uncommitted synthetic data; discard even the temporary schema."""
    root = _cluster()
    story = generate(as_of, seed)
    url = make_conninfo(host=str(root), port=55442, dbname="monori_test")
    with closing(Connection(url)) as db:
        try:
            _verify_target(db, root)
            _migrate_empty(db)
            copy = _create(db, story, "export@example.invalid", secrets.token_urlsafe(32))
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            return _render(story, snapshot(db, copy.user_id))
        finally:
            db.rollback()


def main() -> None:
    """Stream only the canonical public artifact to stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=REFERENCE_DATE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    sys.stdout.buffer.write(build(args.as_of, args.seed))


if __name__ == "__main__":
    main()
