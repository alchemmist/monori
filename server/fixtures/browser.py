# Copyright (c) 2026
"""Prepare private, one-use browser logins outside the application and test runner."""

import argparse
import json
import os
import secrets
import socket
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from psycopg.conninfo import make_conninfo

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.export import _migrate_empty
from monori.server.fixtures.focused import CASES, create_case
from monori.server.fixtures.historical import VISIBILITY, set_visibility
from monori.server.fixtures.postgres import (
    RefusedError,
    _cluster,
    _create,
    _identity,
    _verify_schema,
    _verify_target,
)
from monori.server.fixtures.preview import _check_owner, binding
from monori.server.fixtures.story import generate

MAX_COPIES = 64


def _prepare(
    db: Connection, directory: Path, origin: str, count: int, case: str | None = None
) -> None:
    if not 1 <= count <= MAX_COPIES:
        msg = "Invalid browser pool size"
        raise RefusedError(msg)
    directory.mkdir(mode=0o700)
    story = generate()
    started = time.monotonic()
    for i in range(count):
        password = secrets.token_urlsafe(32)
        email = _identity("browser-" + secrets.token_hex(12), password)
        ids: dict[str, int] = {}
        if case is not None and case in CASES:
            create_case(db, case, email, password)
        else:
            copy = _create(db, story, email, password)
            if case is not None:
                set_visibility(db, copy, case)
            ids = {key: copy.ids[key] for key in ("purchase.pending", "groceries.2026-06-15")}
        record = {
            "origin": origin,
            "email": email,
            "password": password,
            "fingerprint": story.fingerprint(),
            "ids": ids,
            "case": case,
        }
        with (directory / f"{i:04d}.json").open("x") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(record, out)
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    sys.stderr.write(f"{count} private browser copies in {time.monotonic() - started:.2f}s\n")


def _focused(db: Connection, directory: Path, origin: str) -> None:
    copies = int(os.environ.get("MONORI_FOCUSED_COPIES", "0"))
    if copies:
        for name in CASES:
            _prepare(db, directory / name, origin, copies * (4 if name == "filters" else 1), name)


def _seed(directory: Path, origin: str, count: int) -> None:
    """Only a fresh pgtests cluster or the local pod's validated PR binding is eligible."""
    target = urlsplit(origin)
    if os.environ.get("MONORI_FIXTURE_TARGET") == "kosm-pr":
        url, principal, _ = binding()
        number = socket.gethostname().split("-")[2]
        if origin != f"https://monori-pr-{number}.kosm.socrat.alchemmist.xyz":
            msg = "Wrong preview origin"
            raise RefusedError(msg)
        with closing(Connection(url)) as db, db:
            _check_owner(db, principal)
            db.lock()
            _verify_schema(db)
            _prepare(db, directory, origin, count)
            _focused(db, directory, origin)
        return
    root = _cluster()
    if origin != f"http://127.0.0.1:{target.port}" or not target.port:
        msg = "Expected a loopback browser target"
        raise RefusedError(msg)
    url = make_conninfo(host=str(root), port=55442, dbname="monori_test")
    with closing(Connection(url)) as db, db:
        _verify_target(db, root)
        _migrate_empty(db)
        _prepare(db, directory, origin, count)
        _focused(db, directory, origin)
        historical = int(os.environ.get("MONORI_HISTORICAL_COPIES", "0"))
        if historical:
            for case in VISIBILITY:
                _prepare(db, directory / case, origin, historical, case)


def provision(directory: Path, origin: str, count: int) -> None:
    """Publish the manifest directory only after every transaction has committed."""
    if directory.exists() or directory.is_symlink():
        msg = "The browser pool destination must not exist"
        raise RefusedError(msg)
    with TemporaryDirectory(dir=directory.parent) as tmp:
        staged = Path(tmp) / "credentials"
        _seed(staged, origin, count)
        staged.rename(directory)


def main() -> None:
    """Write credential files only to an absent, private directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("origin")
    parser.add_argument("count", type=int)
    args = parser.parse_args()
    provision(args.directory, args.origin, args.count)


if __name__ == "__main__":
    main()
