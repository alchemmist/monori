# Copyright (c) 2026
"""Short-lived bearer sessions for isolated financial accounts, never personal identities."""

import os
import secrets
import sqlite3
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import closing
from itertools import count
from pathlib import Path

from fastapi import HTTPException, Request, Response
from psycopg.conninfo import conninfo_to_dict
from starlette.responses import JSONResponse

from monori.server.app import db
from monori.server.app.sqlite_schema import schema_sql
from monori.server.fixtures.postgres import materialize
from monori.server.fixtures.story import REFERENCE_DATE, generate

# Ledger page, projection and live cursor caches are keyed by user, not database.
# Give every writable account a distinct JS-safe identity for the worker lifetime.
_ids = count(9_000_000_000_000)
_lock = threading.Lock()
_root = tempfile.TemporaryDirectory(prefix="monori-demo-")
_sessions: dict[str, db.DemoSession] = {}
_MAX_SESSIONS = 64
_READ = "demo." + secrets.token_urlsafe()
_FINANCE = frozenset(
    {
        "snapshot",
        "accounts",
        "categories",
        "groups",
        "transactions",
        "transaction-links",
        "transfers",
        "budgets",
        "rules",
        "dashboard",
        "recurring",
        "fns-receipts",
        "export",
        "import",
        "currencies",
    }
)


def writable() -> bool:
    """Only trust deployment configuration, never the incoming Host or Origin."""
    explicit = os.environ.get("MONORI_DEMO_MODE")
    if explicit is not None:
        return explicit == "rw"
    # The Dev chart pins this dedicated database in its init container.
    url = os.environ.get("MONORI_DATABASE_URL")
    if url and conninfo_to_dict(url).get("dbname") == "monori_dev":
        return True
    return os.environ.get("MONORI_FIXTURE_TARGET") == "kosm-pr" or os.environ.get(
        "MONORI_OIDC_REDIRECT_URI"
    ) in {
        "https://prestable.monori.alchemmist.xyz/oidc/callback",
        "https://dev.monori.alchemmist.xyz/oidc/callback",
    }


def _prepare(token: str, *, write: bool) -> db.DemoSession:
    path = Path(_root.name) / secrets.token_hex(16)
    staging = Path(_root.name) / "household.new"
    staging.unlink(missing_ok=True)
    with closing(sqlite3.connect(staging)) as connection:
        connection.row_factory = sqlite3.Row
        connection.executescript(schema_sql())
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO sqlite_sequence(name,seq) VALUES ('users',?)", (next(_ids) - 1,)
        )
        copy = materialize(connection, generate(), "demo@example.invalid", secrets.token_urlsafe())
        connection.commit()
    staging.replace(path)
    expires = time.monotonic() + 7200 if write else float("inf")
    return db.DemoSession(token, path, copy.user_id, writable=write, expires=expires)


def start(request: Request, response: Response) -> dict[str, str | bool]:
    """Resume a private browser copy on reload, or authenticate against the public reader."""
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("x-monori-demo") != "1":
        raise HTTPException(400, "Expected demo session request")
    with _lock:
        now = time.monotonic()
        for key, old in list(_sessions.items()):
            if old.expires <= now:
                del _sessions[key]
                old.path.unlink(missing_ok=True)
        write = writable()
        token = _READ
        if write:
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            if token not in _sessions or token == _READ:
                if len(_sessions.keys() - {_READ}) >= _MAX_SESSIONS:
                    raise HTTPException(503, "All demo sessions are busy")
                token = "demo." + secrets.token_urlsafe()
        if token not in _sessions:
            _sessions[token] = _prepare(token, write=write)
        return {"token": token, "writable": write, "asOf": REFERENCE_DATE.isoformat()}


async def dispatch(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Bind the entire request, including worker threads, to the financial sandbox."""
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    session = _sessions.get(token)
    if (
        session is None
        or session.expires <= time.monotonic()
        or (session.writable and not writable())
    ):
        return JSONResponse({"detail": "Demo session expired"}, status_code=401)
    path = request.url.path
    read = request.method == "GET"
    allowed = path.startswith("/api/") and path.split("/")[2] in _FINANCE
    if not ((allowed and (read or session.writable)) or (read and path == "/api/auth/me")):
        return JSONResponse({"detail": "Not available in this demo"}, status_code=403)
    previous = db.demo_scope.set(session)
    try:
        return await call_next(request)
    finally:
        db.demo_scope.reset(previous)
