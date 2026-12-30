# Copyright (c) 2026
"""Trusted beta startup. No application route accepts a seed request or a database URL."""

import base64
import hashlib
import hmac
import os
import re
import socket
from contextlib import closing
from pathlib import Path

from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.postgres import (
    Copy,
    RefusedError,
    _create,
    _existing,
    _identity,
    _verify_schema,
)
from monori.server.fixtures.story import generate

_HOSTS = {"pg-internal-rw.postgres.svc.cluster.local", "pg-internal-rw.postgres.svc"}
_CA = "/var/run/kosm/postgres/ca.crt"
_NAME = "reviewer"
_REVISIONS = Path(__file__).resolve().parents[1] / "postgres"


def _binding(dsn: str, mode: str, hostname: str) -> tuple[str, str]:
    """Validate the binding and derive a stable reviewer login distinct from the DSN secret."""
    fields = conninfo_to_dict(dsn)
    principal = str(fields.get("user", ""))
    secret = str(fields.get("password", ""))
    if mode == "kosm-pr":
        expected = {
            "user": principal,
            "dbname": principal,
            "password": secret,
            "host": fields.get("host", ""),
            "port": "5432",
            "sslmode": "verify-full",
            "sslrootcert": _CA,
            "connect_timeout": "5",
        }
        valid = (
            re.fullmatch(r"monori-pr-[1-9][0-9]*-[a-f0-9]{8}-[a-z0-9]+-[a-z0-9]+", hostname)
            and re.fullmatch("kosm_[a-f0-9]{32}", principal)
            and expected["host"] in _HOSTS
        )
    elif mode == "internal-smoke":
        expected = {"host": "db", "user": "kosm_test", "dbname": "kosm_test", "password": secret}
        valid = hostname == "monori-beta-smoke"
    else:
        msg = "Explicit disposable preview mode required"
        raise RefusedError(msg)
    if not valid or fields != expected or not re.fullmatch("[a-f0-9]{64}", secret):
        msg = "Preview binding does not match the disposable target"
        raise RefusedError(msg)
    purpose = f"monori:preview:reviewer:v1:{principal}".encode()
    return principal, hmac.new(secret.encode(), purpose, hashlib.sha256).hexdigest()


def _check_owner(db: Connection, principal: str) -> None:
    row = db.execute(
        "SELECT current_database(),current_user,session_user,pg_get_userbyid(datdba),"
        "rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls "
        "OR EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid) "
        "FROM pg_database d JOIN pg_roles r ON r.rolname=current_user "
        "WHERE d.datname=current_database()"
    ).fetchone()
    if row != (principal, principal, principal, principal, False):
        msg = "Expected unprivileged database owner in a dedicated preview"
        raise RefusedError(msg)


_RECURRING_SHAPE = """
    SELECT relname,relkind,relpersistence,relrowsecurity,relispartition,relhasrules,
        ARRAY(SELECT (attname,atttypid,atttypmod,attcollation,attnotnull,attidentity,
                      attgenerated,pg_get_expr(adbin,adrelid))::text
              FROM pg_attribute LEFT JOIN pg_attrdef ON adrelid=attrelid AND adnum=attnum
              WHERE attrelid=r.oid AND attnum>0 AND NOT attisdropped ORDER BY attnum),
        ARRAY(SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=r.oid ORDER BY 1),
        ARRAY(SELECT replace(pg_get_indexdef(indexrelid),current_schema()||'.','')
              FROM pg_index WHERE indrelid=r.oid AND indisvalid ORDER BY 1),
        EXISTS(SELECT FROM pg_trigger WHERE tgrelid=r.oid AND (NOT tgisinternal OR tgenabled<>'O'))
    FROM pg_class r WHERE relnamespace=current_schema()::regnamespace
    AND relname IN ('recurring_transactions','recurring_occurrences') ORDER BY relname
"""


def _upgrade_recurring_preview(db: Connection, migration: Path) -> None:
    """
    Compare a6bf587d's 0047 against a rolled-back 0048 without the new snapshot column.
    """
    db.execute("LOCK TABLE alembic_version IN EXCLUSIVE MODE")
    with db.raw.transaction(force_rollback=True):
        db.raw.execute("""
            CREATE SCHEMA expected;
            SET LOCAL search_path = expected, public;
            CREATE TABLE users (id BIGINT PRIMARY KEY);
            CREATE TABLE alembic_version AS TABLE public.alembic_version;
        """)
        db.raw.execute(migration.read_text())
        db.execute("ALTER TABLE recurring_occurrences DROP COLUMN reminder_snapshot")
        expected = db.execute(_RECURRING_SHAPE).fetchall()
    triggers = db.execute("""
        SELECT pg_get_triggerdef(oid) FROM pg_trigger
        WHERE tgfoid=to_regprocedure('check_recurring_sign()') AND tgenabled='O' ORDER BY tgname
    """).fetchall()
    new_columns = db.execute("""
        SELECT 1 FROM pg_attribute WHERE attrelid='users'::regclass
        AND attname IN ('base_currency','time_zone')
    """).fetchone()
    suffix = " FOR EACH ROW EXECUTE FUNCTION check_recurring_sign()"
    expected_triggers = [
        (f"CREATE TRIGGER {name} BEFORE UPDATE OF {column} ON public.{table}{suffix}",)
        for name, column, table in (
            ("recurring_category_sign", "group_id", "categories"),
            ("recurring_group_sign", "type_id", "category_groups"),
        )
    ]
    actual = db.execute(_RECURRING_SHAPE).fetchall()
    if new_columns or triggers != expected_triggers or actual != expected:
        msg = "Incompatible recurring preview at 0047"
        raise RefusedError(msg)
    db.raw.execute("""
        DROP TRIGGER recurring_category_sign ON categories;
        DROP TRIGGER recurring_group_sign ON category_groups;
        DROP FUNCTION check_recurring_sign();
        UPDATE alembic_version SET version_num='0046' WHERE version_num='0047';
    """)
    db.raw.execute((_REVISIONS / "0047_exchange_rates.sql").read_text())
    db.execute("ALTER TABLE users ADD COLUMN time_zone TEXT NOT NULL DEFAULT 'UTC'")
    db.execute("ALTER TABLE recurring_occurrences ADD COLUMN reminder_snapshot TEXT")
    db.execute("""
        UPDATE recurring_occurrences o SET reminder_snapshot=json_build_object(
            'id',r.id,'accountId',r.account_id,'categoryId',r.category_id,
            'payee',r.payee,'description',r.description,'amount',r.amount,
            'frequency',r.frequency,'interval',r.interval,'startDate',r.start_date,
            'nextDate',o.due_date,'endDate',r.end_date,'autoCreate',r.auto_create<>0,
            'active',r.active<>0
        )::text FROM recurring_transactions r WHERE o.recurring_id=r.id AND o.reminder_pending=1
    """)
    db.execute("UPDATE alembic_version SET version_num='0048' WHERE version_num='0047'")


def _upgrade_amount_preview(db: Connection) -> None:
    """
    Check the 0049 amount columns before applying later preview revisions.

    dc449044 reserved a nonnegative debit. Never infer the sign of a stored value.
    """
    db.execute("LOCK TABLE transactions IN ACCESS EXCLUSIVE MODE")
    columns = db.execute("""
        SELECT a.attname, r.relnatts-a.attnum, a.atttypid='bigint'::regtype AND NOT a.attnotnull
            AND NOT a.atthasdef AND a.attidentity='' AND a.attgenerated=''
        FROM pg_attribute a JOIN pg_class r ON r.oid=a.attrelid
        WHERE r.oid='transactions'::regclass AND r.relkind='r' AND NOT r.relrowsecurity
            AND NOT r.relispartition AND NOT r.relhassubclass AND NOT a.attisdropped
            AND a.attname IN ('base_amount','actual_account_amount','actual_account_debit')
        ORDER BY a.attnum
    """).fetchall()
    constraints = db.execute("""
        SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conrelid='transactions'::regclass AND (contype='c' OR conkey && ARRAY(
            SELECT attnum FROM pg_attribute WHERE attrelid='transactions'::regclass
                AND attname IN ('base_amount','actual_account_amount','actual_account_debit')
        ))
    """).fetchall()
    signed = [("base_amount", 1, True), ("actual_account_amount", 0, True)]
    if columns == signed and not constraints:
        return
    legacy = [("base_amount", 1, True), ("actual_account_debit", 0, True)]
    debit_check = ("transactions_actual_account_debit_check", "CHECK ((actual_account_debit >= 0))")
    if columns != legacy or constraints != [debit_check]:
        msg = "Incompatible transaction amount preview at 0049"
        raise RefusedError(msg)
    populated = "SELECT 1 FROM transactions WHERE actual_account_debit IS NOT NULL LIMIT 1"
    if db.execute(populated).fetchone():
        msg = "Cannot reinterpret stored transaction debits in preview at 0049"
        raise RefusedError(msg)
    db.execute("ALTER TABLE transactions DROP CONSTRAINT transactions_actual_account_debit_check")
    db.execute(
        "ALTER TABLE transactions RENAME COLUMN actual_account_debit TO actual_account_amount"
    )


def _migrate(db: Connection) -> None:
    db.execute("SET LOCAL search_path = public")
    if db.execute("SELECT to_regclass('public.alembic_version')").fetchone() == (None,):
        if db.execute(
            "SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace LIMIT 1"
        ).fetchone():
            msg = "Cannot initialize an unversioned nonempty database"
            raise RefusedError(msg)
        db.raw.execute((_REVISIONS / "0021_oidc_identities.sql").read_text())
        db.execute("INSERT INTO alembic_version VALUES ('0021')")
    if db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0049",)]:
        _upgrade_amount_preview(db)
    for migration in sorted(_REVISIONS.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        version = db.execute("SELECT version_num FROM alembic_version").fetchone()
        if version is not None and migration.name[:4] > str(version[0]):
            if migration.name.startswith("0048"):
                if db.execute("SELECT to_regclass('exchange_rates')").fetchone() == (None,):
                    _upgrade_recurring_preview(db, migration)
                    continue
                db.execute("SELECT base_currency FROM users LIMIT 0")
                db.execute(
                    "SELECT day,code,numerator,denominator,source FROM exchange_rates LIMIT 0"
                )
            db.raw.execute(migration.read_text())
    _verify_schema(db)
    wanted = (_REVISIONS / "revision").read_text().strip()
    if db.execute("SELECT version_num FROM alembic_version").fetchall() != [(wanted,)]:
        msg = "Preview schema revision mismatch"
        raise RefusedError(msg)


def _initialize(db: Connection, principal: str, password: str) -> Copy:
    db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    _check_owner(db, principal)
    db.execute("SELECT pg_advisory_xact_lock(701)")
    db.lock()
    _migrate(db)
    story = generate()
    email = _identity(_NAME, password)
    prior = _existing(db, email, password, story)
    if prior:
        return prior
    copy = _create(db, story, email, password)
    db.raw.execute(
        sql.SQL(
            "ALTER TABLE bank_connections ADD CONSTRAINT preview_no_review_sync "
            "CHECK (user_id <> {})"
        ).format(sql.Literal(copy.user_id))
    )
    return copy


def binding() -> tuple[str, str, str]:
    """Validate the platform-only target without falling back to the application database."""
    dsn = os.environ.get("KOSM_POSTGRES_DSN", "")
    if not dsn or any(os.environ.get(key) for key in ("PGOPTIONS", "PGHOSTADDR", "PGSERVICE")):
        msg = "Missing or overridden preview target"
        raise RefusedError(msg)
    principal, password = _binding(
        dsn, os.environ.get("MONORI_FIXTURE_TARGET", ""), socket.gethostname()
    )
    return dsn, principal, password


def connection_key() -> str:
    """Derive an API-only Fernet key independent of the reviewer login and pod name."""
    dsn, principal, _ = binding()
    secret = str(conninfo_to_dict(dsn)["password"])
    purpose = f"monori:preview:connections:v1:{principal}".encode()
    return base64.urlsafe_b64encode(hmac.digest(secret.encode(), purpose, "sha256")).decode()


def prepare() -> None:
    """Bootstrap only a validated, owned preview, with migrations and marker in one commit."""
    dsn, principal, password = binding()
    with closing(Connection(dsn)) as db, db:
        _initialize(db, principal, password)
