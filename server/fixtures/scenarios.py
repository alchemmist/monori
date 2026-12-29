# Copyright (c) 2026
"""Resolve every persisted reference handle against tenant-owned business facts."""

import json

from monori.common import JsonValue
from monori.server.app.db_records import db_int, db_str
from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.provenance import IMPORT_KEYS
from monori.server.fixtures.story import generate


def _unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, int]:
    values = {key: value for key, value in pairs if type(value) is int}
    if len(values) != len(pairs):
        msg = "Expected unique integer handles"
        raise ValueError(msg)
    return values


def inspect_handles(db: Connection, uid: int, counts: dict[str, int]) -> list[str]:
    """Report semantic keys only, never raw values from the private lookup."""
    story = generate()
    marker = db.execute(
        "SELECT lookup,fingerprint,version FROM fixture_copies WHERE user_id=?", (uid,)
    ).fetchone()
    if not marker or marker[1:] != (story.fingerprint(), story.version):
        return ["fixture_copies: wrong reference version or fingerprint; check story.py"]
    try:
        ids = json.loads(db_str(marker[0]), object_pairs_hook=_unique)
    except ValueError:
        return ["fixture_copies: malformed or duplicate keys in lookup; check postgres.py"]
    keys = {item.key for item in (*story.accounts, *story.categories, *story.goals, *story.entries)}
    if not isinstance(ids, dict) or ids.keys() != keys:
        return ["fixture_copies: missing or unexpected lookup keys; check postgres.py"]
    errors: list[str] = []

    def compare(
        name: str, query: str, expected: dict[str, tuple[str | int | bool | None, ...]]
    ) -> None:
        owned = {db_int(row[0]): row[1:] for row in db.execute(query, (uid,)).fetchall()}
        failed = [key for key, fact in expected.items() if owned.get(ids[key]) != fact]
        counts[name] = len(expected) - len(failed)
        if failed or len({ids[key] for key in expected}) != len(expected):
            detail = ", ".join(failed[:5]) or "duplicate IDs"
            errors.append(f"{name}: check ownership and facts in postgres.py for {detail}")

    compare(
        "accounts",
        "SELECT id,name,type,opening_balance,off_budget,archived FROM accounts WHERE user_id=?",
        {a.key: (a.name, a.kind, a.opening, a.off_budget, a.archived) for a in story.accounts},
    )
    compare(
        "categories",
        "SELECT c.id,c.name,g.name FROM categories c JOIN category_groups g ON g.id=c.group_id "
        "WHERE g.user_id=? AND c.goal_target IS NULL",
        {c.key: (c.name, c.group) for c in story.categories},
    )
    compare(
        "goals",
        "SELECT c.id,c.name,c.goal_status,c.goal_target,c.goal_target_date FROM categories c "
        "JOIN category_groups g ON g.id=c.group_id WHERE g.user_id=? AND c.goal_target IS NOT NULL",
        {g.key: (g.name, g.status, g.target, g.deadline.isoformat()) for g in story.goals},
    )
    categories = {e.key: ids[e.category] if e.category else None for e in story.entries}
    compare(
        "transactions",
        "SELECT t.id,t.account_id,left(t.date,10),t.amount,t.description,t.comment,t.hidden,"
        "t.category_id,t.source "
        "FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.user_id=?",
        {
            e.key: (
                ids[e.account],
                e.day.isoformat(),
                e.amount,
                e.description,
                e.comment,
                e.hidden,
                categories[e.refund_of or e.key],
                "import" if e.key in IMPORT_KEYS else "manual",
            )
            for e in story.entries
        },
    )
    return errors
