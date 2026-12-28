# Copyright (c) 2026
"""Match saved category keywords and fingerprint conflicts for a later commit."""

import hashlib
import json

from pydantic import TypeAdapter

from monori.server.app.db import DatabaseConnection
from monori.server.app.db_records import (
    CategoryOwnershipRecord,
    row_int,
    row_str,
)
from monori.server.app.routers.categories_models import (
    HistoryConflict,
)
from monori.server.app.rule_history import eligible_rows, history_seed
from monori.server.app.rules import Facts, load_engine


def _keywords(text: str) -> set[str]:
    return {word.strip().lower() for word in text.split("|") if word.strip()}


_KEYWORD_ROW = TypeAdapter(tuple[str, int, int | None, Facts, list[int]])


def _history_matches(
    c: DatabaseConnection, uid: int, category: CategoryOwnershipRecord
) -> tuple[dict[int, int | None], dict[int, HistoryConflict], str]:
    engine = load_engine(c, uid)
    digest = hashlib.sha256(history_seed(c, uid, engine))
    digest.update(json.dumps(("keywords", category.id, category.keywords)).encode())
    words = _keywords(category.keywords)
    conflicts: dict[int, HistoryConflict] = {}
    matches: dict[int, int | None] = {}
    if not words:
        return matches, conflicts, digest.hexdigest()
    sign = 1 if category.type == "income" else -1
    names, rules = _other_categories(c, uid, category, sign)
    for key, tx, assigned, facts in eligible_rows(c, uid):
        if facts.amount * sign <= 0:
            continue
        description = facts.description
        normalized = description.lower()
        if not any(word in normalized for word in words):
            continue
        matches[tx] = assigned
        winner = next(engine.matching(facts), None)
        others = _competing_categories(
            rules, normalized, winner.category if winner else None, category.id
        )
        if others:
            conflicts[tx] = HistoryConflict(
                tx, description, [names[k] for k in others], matches[tx]
            )
        digest.update(_KEYWORD_ROW.dump_json((key, tx, assigned, facts, others)))
    return matches, conflicts, digest.hexdigest()


def _other_categories(
    c: DatabaseConnection, uid: int, category: CategoryOwnershipRecord, sign: int
) -> tuple[dict[int, str], dict[int, set[str]]]:

    names = {}
    rules = {}
    for row in c.execute(
        "SELECT c.id, c.name, c.keywords FROM categories c"
        " JOIN category_groups g ON g.id=c.group_id"
        " JOIN category_group_types t ON t.id=g.type_id"
        " WHERE g.user_id=? AND c.id<>? AND c.archived=0"
        " AND t.transaction_sign=? ORDER BY c.id",
        (uid, category.id, sign),
    ):
        cid = row_int(row, "id")
        names[cid] = row_str(row, "name")
        if keys := _keywords(row_str(row, "keywords")):
            rules[cid] = keys

    return names, rules


def _competing_categories(
    rules: dict[int, set[str]], normalized: str, winner: int | None, selected: int
) -> list[int]:

    others = [cid for cid, keys in rules.items() if any(key in normalized for key in keys)]
    if winner is not None and winner != selected and winner not in others:
        others.insert(0, winner)

    return others
