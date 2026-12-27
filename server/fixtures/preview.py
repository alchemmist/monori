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
    # Kosm already supplies an independent random key per binding. Derive a
    # separate login value that survives pod replacement, never the DSN itself.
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
    for migration in sorted(_REVISIONS.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        version = db.execute("SELECT version_num FROM alembic_version").fetchone()
        if version is not None and migration.name[:4] > str(version[0]):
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
