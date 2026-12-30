# Copyright (c) 2026
"""Materialize one household atomically in a private local PostgreSQL cluster."""

import argparse
import json
import os
import re
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from psycopg.conninfo import make_conninfo
from pydantic import TypeAdapter

from monori.server.app.admin import admin_emails
from monori.server.app.db_records import db_int, db_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import snapshot
from monori.server.app.emails import canonical_email
from monori.server.app.importer import tx_hash
from monori.server.app.pg_runtime import Connection
from monori.server.app.routers.auth_router import MIN_PASSWORD_LEN
from monori.server.app.routers.dashboard import Layout, Widget, widgets
from monori.server.app.routers.rules import check, store
from monori.server.app.rules import Condition, Group, Rule, Rules, load_engine
from monori.server.app.security import hash_password, sso_only_users, verify_password
from monori.server.app.transfer_service import LinkRequest, link
from monori.server.fixtures.postgres_imports import import_purchases, link_receipts
from monori.server.fixtures.provenance import IMPORT_KEYS
from monori.server.fixtures.story import DEFAULT_SEED, REFERENCE_DATE, Story, generate


class RefusedError(RuntimeError):
    """The target or existing copy does not satisfy the fixture contract."""


@dataclass(frozen=True)
class Copy:
    """Private lookup for trusted orchestration, not a public snapshot."""

    user_id: int
    ids: dict[str, int]
    created: bool


def _cluster() -> Path:
    if os.environ.get("MONORI_FIXTURE_TARGET") != "private-pgtests":
        msg = "Explicit private-pgtests target required"
        raise RefusedError(msg)
    root = Path(os.environ.get("MONORI_TEST_CLUSTER", ""))
    if (
        not root.is_absolute()
        or not root.is_dir()
        or root.is_symlink()
        or "," in str(root)
        or any(os.environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"))
        or not re.fullmatch(r"monori-pgtests\.[a-zA-Z0-9]+", root.name)
        or root.stat().st_uid != os.getuid()
        or root.stat().st_mode & 0o077
        or (root / "db").is_symlink()
        or not (root / "fixture-cluster").is_file()
        or not (root / ".s.PGSQL.55442").is_socket()
    ):
        msg = "Expected a private pgtests socket directory"
        raise RefusedError(msg)
    return root.resolve()


def _verify_target(db: Connection, root: Path) -> None:
    db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
    _check_cluster(db, root)
    db.execute("SET LOCAL search_path = pg_catalog, public")
    db.lock()


def _check_cluster(db: Connection, root: Path) -> None:
    row = db.execute(
        "SELECT current_setting('data_directory'), current_database(),"
        " inet_server_addr() IS NULL, current_setting('listen_addresses'),"
        " pg_get_userbyid(datdba) = current_user, system_identifier::text"
        " FROM pg_database, pg_control_system() WHERE datname=current_database()"
    ).fetchone()
    if (
        row is None
        or row[5] != (root / "fixture-cluster").read_text().strip()
        or row[1:5] != ("monori_test", True, "", True)
        or Path(db_str(row[0])).resolve() != root / "db"
    ):
        msg = "Not the owned socket-only disposable cluster"
        raise RefusedError(msg)


def _verify_schema(db: Connection) -> None:
    if db.execute("SELECT version_num FROM alembic_version").fetchall() != [("0049",)]:
        msg = "Unsupported PostgreSQL revision; review the fixture mapping"
        raise RefusedError(msg)


def _existing(db: Connection, email: str, password: str, story: Story) -> Copy | None:
    if db.execute("SELECT to_regclass('public.fixture_copies')").fetchone() != (None,):
        row = db.execute(
            "SELECT f.user_id,f.fingerprint,f.lookup,u.email,u.email_canonical,"
            "u.is_admin,u.password_hash,f.version FROM fixture_copies f "
            "LEFT JOIN users u ON u.id=f.user_id "
            "WHERE f.email=?",
            (email,),
        ).fetchone()
        if row is not None:
            if (
                row[7] != story.version
                or row[1] != story.fingerprint()
                or row[3:6] != (email, email, 0)
                or not verify_password(db_str(row[6]), password)
            ):
                msg = "Existing fixture identity or version differs; use a fresh copy"
                raise RefusedError(msg)
            ids = TypeAdapter(dict[str, int]).validate_json(db_str(row[2]), strict=True)
            return Copy(db_int(row[0]), ids, created=False)
    if db.execute(
        "SELECT 1 FROM users WHERE email=? OR email_canonical=?", (email, email)
    ).fetchone():
        msg = "Refusing to adopt an unmarked user"
        raise RefusedError(msg)
    return None


def _catalog(
    db: DatabaseConnection,
    story: Story,
    uid: int,
    *,
    prefix: str = "",
    names: set[str] | None = None,
) -> dict[str, int]:
    ids: dict[str, int] = {}
    for pos, account in enumerate(story.accounts, 1):
        name = account.name
        if names is not None:
            index = 1
            while name in names:
                index += 1
                name = f"{account.name} (Demo {index})"
            names.add(name)
        ids[account.key] = db_int(
            db.execute(
                "INSERT INTO accounts(user_id,name,type,opening_balance,off_budget,archived,sort) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    uid,
                    name,
                    account.kind,
                    account.opening,
                    int(account.off_budget),
                    int(account.archived),
                    pos,
                ),
            ).lastrowid
        )
    if not prefix:
        db.execute("UPDATE users SET default_account_id=? WHERE id=?", (ids["account.main"], uid))
    groups: dict[str, int] = {}
    periods = sorted({(e.day.year, e.day.month) for e in story.entries})
    for pos, category in enumerate(story.categories, 1):
        if category.group not in groups:
            groups[category.group] = db_int(
                db.execute(
                    "INSERT INTO category_groups(user_id,name,sort,type_id) "
                    "SELECT ?,?,?,id FROM category_group_types WHERE type=?",
                    (uid, prefix + category.group, len(groups) + 1, category.kind),
                ).lastrowid
            )
        cid = db_int(
            db.execute(
                "INSERT INTO categories(group_id,name,sort) VALUES (?,?,?)",
                (groups[category.group], category.name, pos),
            ).lastrowid
        )
        ids[category.key] = cid
        if category.plan is not None:
            db.executemany(
                "INSERT INTO budgets(category_id,year,month,amount) VALUES (?,?,?,?)",
                ((cid, year, month, category.plan) for year, month in periods),
            )
    return ids


def _goals(
    db: DatabaseConnection, story: Story, uid: int, ids: dict[str, int], *, prefix: str = ""
) -> None:
    group = db_int(
        db.execute(
            "INSERT INTO category_groups(user_id,name,sort,type_id) "
            "SELECT ?,?,?,id FROM category_group_types WHERE type='goal'",
            (uid, prefix + "Savings", len({c.group for c in story.categories}) + 1),
        ).lastrowid
    )
    for pos, goal in enumerate(story.goals, 1):
        cid = db_int(
            db.execute(
                "INSERT INTO categories(group_id,name,sort,goal_target,goal_status,"
                "goal_target_date,archived) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    group,
                    goal.name,
                    pos,
                    goal.target,
                    goal.status,
                    goal.deadline.isoformat(),
                    int(goal.status == "archived"),
                ),
            ).lastrowid
        )
        ids[goal.key] = cid
        db.executemany(
            "INSERT INTO budgets(category_id,year,month,amount) VALUES (?,?,?,?)",
            ((cid, period.year, period.month, goal.monthly) for period in goal.periods()),
        )


def _rules(db: DatabaseConnection, story: Story, uid: int, ids: dict[str, int]) -> None:
    document = Rules(
        revision=0,
        rules=[
            Rule(
                id=r.key,
                name=r.name,
                enabled=r.enabled,
                category=ids[r.category],
                when=Group(
                    mode="all",
                    nodes=[Condition(field="description", op="contains", value=r.contains)],
                ),
            )
            for r in story.rules
        ],
    )
    check(load_engine(db, uid), document)
    store(db, uid, document)
    db.execute(
        "UPDATE activity_events SET created_at=? WHERE user_id=? AND kind='rules.saved'",
        (f"{story.as_of.isoformat()}T12:00:00+00:00", uid),
    )


def _dashboard(db: DatabaseConnection, story: Story, uid: int, ids: dict[str, int]) -> None:
    items = []
    for card in story.cards:
        key = f"account:{ids[card.key]}" if card.key.startswith("account.") else card.key
        items.append(Widget(i=key, x=card.x, y=card.y, w=card.width, h=card.height))
    layout = Layout(revision=1, items=items)
    db.execute(
        "INSERT INTO dashboard_layouts(user_id,revision,document) VALUES (?,?,?)",
        (uid, layout.revision, widgets.dump_json(layout.items).decode()),
    )


def _ledger(db: DatabaseConnection, story: Story, uid: int, ids: dict[str, int]) -> None:
    import_purchases(db, story.evidence, ids)
    for entry in story.entries:
        if entry.key in IMPORT_KEYS:
            continue
        day = entry.day.isoformat()
        account = ids[entry.account]
        category = ids[entry.category] if entry.category and not entry.refund_of else None
        ids[entry.key] = db_int(
            db.execute(
                "INSERT INTO transactions(account_id,date,amount,description,comment,"
                "category_id,hidden,hash,source) "
                "VALUES (?,?,?,?,?,?,?,?,'manual')",
                (
                    account,
                    day,
                    entry.amount,
                    entry.description,
                    entry.comment,
                    category,
                    int(entry.hidden),
                    tx_hash(account, day, entry.amount, entry.description),
                ),
            ).lastrowid
        )
    for entry in story.entries:
        tid = ids[entry.key]
        for pos, (key, amount) in enumerate(entry.parts):
            db.execute(
                "INSERT INTO splits(transaction_id,category_id,amount,sort) VALUES (?,?,?,?)",
                (tid, ids[key], amount, pos),
            )
        if entry.incoming_from:
            transfer = link(db, uid, LinkRequest(ids[entry.incoming_from], tid))
            db.execute(
                "UPDATE transfers SET created_at=? WHERE id=?",
                (f"{entry.day.isoformat()}T12:00:00", transfer),
            )
        if entry.refund_of:
            db.execute(
                "INSERT INTO refund_links(refund_tx_id,original_tx_id) VALUES (?,?)",
                (tid, ids[entry.refund_of]),
            )
            if entry.category:
                db.execute(
                    "UPDATE transactions SET category_id=? WHERE id=?", (ids[entry.category], tid)
                )


def materialize(db: DatabaseConnection, story: Story, email: str, password: str) -> Copy:
    """Install the same full household in an empty, isolated account on either engine."""
    db.execute(
        "INSERT INTO category_group_types(type,transaction_sign,is_goal) VALUES "
        "('income',1,0),('expense',-1,0),('goal',-1,1) ON CONFLICT(type) DO NOTHING"
    )
    uid = db_int(
        db.execute(
            "INSERT INTO users(email,email_canonical,password_hash,created_at) VALUES (?,?,?,?)",
            (email, email, hash_password(password), f"{story.entries[0].day.isoformat()}T00:00:00"),
        ).lastrowid
    )
    ids = _catalog(db, story, uid)
    _goals(db, story, uid, ids)
    _ledger(db, story, uid, ids)
    link_receipts(db, uid, story.evidence, ids)
    _rules(db, story, uid, ids)
    _dashboard(db, story, uid, ids)
    visible = snapshot(db, uid)
    if {tx.id for tx in visible.transactions} != {
        ids[e.key] for e in story.entries if not e.hidden
    }:
        msg = "Snapshot membership differs from story"
        raise RefusedError(msg)
    return Copy(uid, ids, created=True)


def _create(db: Connection, story: Story, email: str, password: str) -> Copy:
    db.execute(
        "CREATE TABLE IF NOT EXISTS public.fixture_copies ("
        "email text PRIMARY KEY,user_id bigint UNIQUE NOT NULL REFERENCES users(id),"
        "fingerprint text NOT NULL,version integer NOT NULL,lookup text NOT NULL)"
    )
    copy = materialize(db, story, email, password)
    uid, ids = copy.user_id, copy.ids
    db.execute(
        "INSERT INTO fixture_copies(email,user_id,fingerprint,version,lookup) VALUES (?,?,?,?,?)",
        (email, uid, story.fingerprint(), story.version, json.dumps(ids, sort_keys=True)),
    )
    return Copy(uid, ids, created=True)


def _identity(name: str, password: str) -> str:
    email = canonical_email(f"{name}@example.invalid")
    if (
        not re.fullmatch("[a-z][a-z0-9-]{0,40}", name)
        or len(password) < MIN_PASSWORD_LEN
        or email in {canonical_email(e) for e in admin_emails()}
        or sso_only_users() is not None
    ):
        msg = "Expected a non-admin local password identity"
        raise RefusedError(msg)
    return email


def seed(story: Story, password: str, *, name: str = "demo") -> Copy:
    """Initialize once, never reset an existing ledger or accept an arbitrary DSN."""
    root = _cluster()
    email = _identity(name, password)
    url = make_conninfo(host=str(root), port=55442, dbname="monori_test")
    with closing(Connection(url)) as db, db:
        _verify_target(db, root)
        _verify_schema(db)
        return _existing(db, email, password, story) or _create(db, story, email, password)


def main() -> None:
    """Print non-secret provisioning metadata for local orchestration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="demo")
    parser.add_argument("--as-of", type=date.fromisoformat, default=REFERENCE_DATE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    story = generate(args.as_of, args.seed)
    try:
        copy = seed(story, os.environ.get("MONORI_FIXTURE_PASSWORD", ""), name=args.name)
    except RefusedError as exc:
        parser.error(str(exc))
    json.dump(
        {
            "version": story.version,
            "as_of": story.as_of.isoformat(),
            "seed": story.seed,
            "fingerprint": story.fingerprint(),
            "created": copy.created,
        },
        sys.stdout,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
