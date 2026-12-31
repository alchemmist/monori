# Copyright (c) 2026
"""Compare a bounded PostgreSQL Alembic transition on disposable databases only."""

import logging
from io import StringIO
from pathlib import Path
from time import monotonic

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection

ROOT = Path(__file__).parent


def configuration(output: StringIO | None = None) -> Config:
    """Require a single contiguous graph matching the packaged marker."""
    config = Config(output_buffer=output)
    config.set_main_option("script_location", str(ROOT))
    graph = ScriptDirectory.from_config(config)
    marker = (ROOT.parent / "revision").read_text().strip()
    if graph.get_heads() != [marker] or [item.revision for item in graph.walk_revisions()] != [
        "0051",
        "0050",
        "0049",
        "0048",
    ]:
        message = "Unreviewed PostgreSQL graph or image marker"
        raise ValueError(message)
    return config


def plan(target: str = "0051") -> str:
    """Emit the entire shadow range, including Alembic's version update."""
    buffer = StringIO()
    command.upgrade(configuration(buffer), f"0048:{target}", sql=True)
    return buffer.getvalue()


def inspect_schema(db: Connection) -> str:
    """Verify the anchor objects and exact postconditions of the amount expansion."""
    versions = list(
        MigrationContext.configure(db, opts={"version_table_schema": "public"}).get_current_heads()
    )
    if versions not in (["0048"], ["0049"], ["0050"], ["0051"]):
        message = "Unsupported PostgreSQL baseline"
        raise ValueError(message)
    marker = db.exec_driver_sql("""
        SELECT format_type(atttypid, atttypmod), attnotnull
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.alembic_version'::regclass AND attname = 'version_num'
    """).one()
    if marker != ("character varying(32)", True):
        message = "Unexpected PostgreSQL version marker"
        raise ValueError(message)
    db.exec_driver_sql("SELECT recurring_id FROM public.recurring_occurrences LIMIT 0")
    columns = db.exec_driver_sql("""
        SELECT attname, format_type(atttypid, atttypmod), attnotnull, atthasdef,
               attidentity, attgenerated, attnum
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.transactions'::regclass AND attnum > 0 AND NOT attisdropped
        ORDER BY attnum
    """).all()
    names = ("base_amount", "actual_account_amount")
    actual = [tuple(row) for row in columns if row[0] in names]
    expected = [
        (name, "bigint", False, False, "", "", len(columns) - 1 + i) for i, name in enumerate(names)
    ]
    if actual != (expected if versions != ["0048"] else []):
        message = "Transaction amount catalog drift"
        raise ValueError(message)
    push = db.exec_driver_sql("""
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns WHERE table_schema='public'
        AND table_name IN ('push_devices', 'push_outbox') ORDER BY table_name, ordinal_position
    """).all()
    layout = {
        "push_devices": "registration user_id installation environment topic digest encrypted",
        "push_outbox": "registration event batch attempts available expires",
    }
    integers = {"user_id", "attempts", "available", "expires"}
    target = [
        (table, name, "bigint" if name in integers else "text", "NO", None)
        for table, fields in layout.items()
        for name in fields.split()
    ]
    if push != (target if versions >= ["0050"] else []):
        message = "Push catalog drift"
        raise ValueError(message)
    receipts = db.exec_driver_sql("""
        SELECT column_name, data_type, is_nullable, column_default
        FROM information_schema.columns WHERE table_schema='public'
        AND table_name='financial_create_receipts' ORDER BY ordinal_position
    """).all()
    expected_receipts = [
        (name, "bigint" if name == "user_id" else "text", "NO", None)
        for name in ("user_id", "idempotency_key", "request_hash", "result_id")
    ]
    if receipts != (expected_receipts if versions == ["0051"] else []):
        message = "Financial create receipts catalog drift"
        raise ValueError(message)
    return str(versions[0])


def rehearse(db: Connection, target: str = "0051") -> str:
    """Apply or verify the pinned target inside a private fixture transaction."""
    config = configuration()
    if not db.in_transaction() or db.exec_driver_sql(
        "SELECT current_database(), inet_server_addr()"
    ).one() != ("monori_test", None):
        message = "Expected private PostgreSQL test socket and transaction"
        raise ValueError(message)
    db.exec_driver_sql("SET LOCAL search_path = pg_catalog, public, pg_temp")
    db.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
    db.exec_driver_sql("SET LOCAL statement_timeout = '30s'")
    start = monotonic()
    db.exec_driver_sql("LOCK TABLE public.alembic_version IN EXCLUSIVE MODE")
    locked = monotonic()
    current = inspect_schema(db)
    if target not in {"0049", "0050", "0051"} or current > target:
        msg = "Unsupported shadow target"
        raise ValueError(msg)
    if current == target:
        return "no-op"
    config.attributes["connection"] = db
    command.upgrade(config, target)
    if inspect_schema(db) != target:
        message = "Upgrade missed target"
        raise RuntimeError(message)
    logging.getLogger(__name__).info(
        "lock=%.3fs upgrade=%.3fs", locked - start, monotonic() - locked
    )
    return "applied"
