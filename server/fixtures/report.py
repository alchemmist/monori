# Copyright (c) 2026
"""Build a coverage report for a fresh, migrated, uncommitted reference tenant."""

import argparse
import json
import secrets
import sys
from contextlib import closing
from dataclasses import asdict

from psycopg.conninfo import make_conninfo

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.catalog import DISPOSITIONS, inspect_coverage
from monori.server.fixtures.export import _migrate_empty
from monori.server.fixtures.policy import EXCEPTIONS, TABLES
from monori.server.fixtures.postgres import _cluster, _create, _verify_target
from monori.server.fixtures.story import generate


def main() -> None:
    """Print redacted results and return nonzero when contract violations are present."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    story = generate()
    root = _cluster()
    with closing(Connection(make_conninfo(host=str(root), port=55442, dbname="monori_test"))) as db:
        try:
            _verify_target(db, root)
            _migrate_empty(db)
            copy = _create(db, story, "coverage@example.invalid", secrets.token_urlsafe(32))
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            result = inspect_coverage(db, copy.user_id)
        finally:
            db.rollback()
    if args.json:
        json.dump(
            {
                "version": story.version,
                "asOf": story.as_of.isoformat(),
                "fingerprint": story.fingerprint(),
                "tables": {k: asdict(v) for k, v in TABLES.items()},
                "exceptions": EXCEPTIONS,
                "state_exceptions": DISPOSITIONS,
                **asdict(result),
            },
            sys.stdout,
            sort_keys=True,
        )
        sys.stdout.write("\n")
    else:
        sys.stdout.write(f"Household v{story.version} {story.as_of} {story.fingerprint()}\n")
        for name, policy in TABLES.items():
            status = result.rows.get(name, policy.expected)
            sys.stdout.write(
                f"{name}: {policy.scope} ({len(policy.columns.split())} columns) {status}\n"
            )
        for capability, count in result.resolved.items():
            sys.stdout.write(f"Resolved {capability}: {count} semantic keys\n")
        for error in result.errors:
            sys.stderr.write(f"{error}\n")
    if result.errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
