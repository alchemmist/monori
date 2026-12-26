# Copyright (c) 2026
"""Provide backend functionality."""

import hashlib
import json
import sqlite3
from typing import Annotated

import monori_mfk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import ConfigDict, Field, TypeAdapter, model_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonValue
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import (
    CategoryOwnershipRecord,
    GoalGroupRecord,
    row_int,
    row_optional_int,
    row_str,
)
from monori.server.app.deps import IdResponse, begin_ledger_read, conn
from monori.server.app.domain_types import GoalStatus
from monori.server.app.routers.rules import history_seed
from monori.server.app.rules import Facts, load_engine
from monori.server.app.value_types import MAX_MONEY

router = APIRouter(prefix="/api/categories", tags=["categories"])
NAME_TAKEN_SQL = (
    "SELECT c.id FROM categories c JOIN category_groups g ON g.id = c.group_id"
    " WHERE g.user_id=? AND c.group_id=? AND c.name=? AND c.id<>?"
)


_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class CategoryBody:
    """Represent CategoryBody."""

    name: str
    group_id: int = Field(alias="groupId")
    keywords: str = ""
    goal_target: int | None = Field(default=None, alias="goalTarget")
    goal_target_date: str | None = Field(default=None, alias="goalTargetDate")


@pydantic_dataclass(config=_CONFIG)
class CategoryPatch:
    """Represent CategoryPatch."""

    name: str | None = None
    group_id: int | None = Field(default=None, alias="groupId")
    keywords: str | None = None
    archived: bool | None = None
    goal_target: int | None = Field(default=None, alias="goalTarget")
    goal_target_date: str | None = Field(default=None, alias="goalTargetDate")
    goal_status: GoalStatus | None = Field(default=None, alias="goalStatus")
    goal_target_provided: bool = Field(default=False, exclude=True, repr=False)
    goal_target_date_provided: bool = Field(default=False, exclude=True, repr=False)

    @model_validator(mode="before")
    @classmethod
    def record_presence(cls, values: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Handle record presence."""
        values["goal_target_provided"] = "goalTarget" in values or "goal_target" in values
        values["goal_target_date_provided"] = (
            "goalTargetDate" in values or "goal_target_date" in values
        )
        return values


@pydantic_dataclass(config=_CONFIG)
class ArchiveGoalBody:
    """Represent ArchiveGoalBody."""


@pydantic_dataclass(config=_CONFIG)
class Reorder:
    """Represent Reorder."""

    ids: list[int]


@pydantic_dataclass(config=_CONFIG)
class MergeBody:
    """Represent MergeBody."""

    into: int


@pydantic_dataclass(config=_CONFIG)
class OkResponse:
    """Represent OkResponse."""

    ok: bool


def _merge_keywords(a: str, b: str) -> str:
    seen, out = set(), []
    for raw_keyword in [*str(a or "").split("|"), *str(b or "").split("|")]:
        keyword = raw_keyword.strip()
        key = keyword.lower()
        if keyword and key not in seen:
            seen.add(key)
            out.append(keyword)
    return "|".join(out)


def _owned_category(c: DatabaseConnection, cat_id: int, uid: int) -> CategoryOwnershipRecord | None:
    row = c.execute(
        "SELECT c.id, c.keywords, c.goal_target, t.type, t.is_goal"
        " FROM categories c JOIN category_groups g ON g.id = c.group_id"
        " JOIN category_group_types t ON t.id = g.type_id"
        " WHERE c.id=? AND g.user_id=?",
        (cat_id, uid),
    ).fetchone()
    return CategoryOwnershipRecord.from_row(row) if row is not None else None


def _name_taken(
    c: DatabaseConnection,
    uid: int,
    group_id: int,
    name: str,
    except_id: int | None = None,
) -> bool:
    dup = c.execute(
        NAME_TAKEN_SQL,
        (uid, group_id, name, except_id if except_id is not None else 0),
    ).fetchone()
    return dup is not None


@router.post("")
def create_category(
    body: CategoryBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> IdResponse:
    """Handle create category."""
    uid = user.id
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "name cannot be empty")
    c = conn()
    try:
        begin_write(c)
        group = c.execute(
            "SELECT g.id, t.is_goal FROM category_groups g"
            " JOIN category_group_types t ON t.id=g.type_id"
            " WHERE g.id=? AND g.user_id=?",
            (body.group_id, uid),
        ).fetchone()
        if not group:
            raise HTTPException(400, "unknown group")
        group_record = GoalGroupRecord.from_row(group)
        keywords = body.keywords
        goal_target = body.goal_target
        if group_record.is_goal and goal_target is None:
            raise HTTPException(400, "goalTarget is required for goal categories")
        if _name_taken(c, uid, body.group_id, name):
            raise HTTPException(409, "category with this name already exists")
        max_sort_row = c.execute(
            "SELECT COALESCE(MAX(c.sort),0) AS sort FROM categories c"
            " JOIN category_groups g ON g.id = c.group_id WHERE g.user_id=?",
            (uid,),
        ).fetchone()
        if max_sort_row is None:
            raise ValueError
        max_sort = row_int(max_sort_row, "sort")
        cur = c.execute(
            "INSERT INTO categories (group_id, name, keywords, sort, goal_target, goal_status,"
            " goal_target_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                body.group_id,
                name,
                keywords,
                max_sort + 1,
                goal_target if group_record.is_goal else None,
                GoalStatus.ACTIVE if group_record.is_goal else None,
                body.goal_target_date if group_record.is_goal else None,
            ),
        )
        c.commit()
        return IdResponse(id=cur.lastrowid)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "category with this name already exists") from None
    finally:
        c.close()


@router.patch("/{cat_id}")
def patch_category(
    cat_id: int,
    patch: CategoryPatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle patch category."""
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        category = _owned_category(c, cat_id, uid)
        if not category:
            raise HTTPException(404, "category not found")
        _update_category_name(c, cat_id, uid, patch)
        goal_fields_allowed = _move_category(c, cat_id, uid, category, patch)
        _update_category_fields(c, cat_id, patch)
        _update_goal_fields(c, cat_id, patch, allowed=goal_fields_allowed)
        c.commit()
        return OkResponse(ok=True)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "category with this name already exists") from None
    finally:
        c.close()


def _update_category_name(
    c: DatabaseConnection,
    cat_id: int,
    uid: int,
    patch: CategoryPatch,
) -> None:
    if patch.name is not None:
        group_id = patch.group_id
        if group_id is None:
            row = c.execute("SELECT group_id FROM categories WHERE id=?", (cat_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "category not found")
            group_id = row_int(row, "group_id")
        if _name_taken(c, uid, group_id, patch.name, except_id=cat_id):
            raise HTTPException(409, "category with this name already exists")
        c.execute("UPDATE categories SET name=? WHERE id=?", (patch.name, cat_id))


def _move_category(
    c: DatabaseConnection,
    cat_id: int,
    uid: int,
    category: CategoryOwnershipRecord,
    patch: CategoryPatch,
) -> bool:
    if patch.group_id is None:
        return category.is_goal
    target_group = c.execute(
        "SELECT g.id, t.is_goal FROM category_groups g"
        " JOIN category_group_types t ON t.id=g.type_id"
        " WHERE g.id=? AND g.user_id=?",
        (patch.group_id, uid),
    ).fetchone()
    if not target_group:
        raise HTTPException(400, "unknown group")
    name_row = c.execute("SELECT name FROM categories WHERE id=?", (cat_id,)).fetchone()
    if name_row is None:
        raise HTTPException(404, "category not found")
    if _name_taken(c, uid, patch.group_id, row_str(name_row, "name"), except_id=cat_id):
        raise HTTPException(409, "category with this name already exists")
    target = GoalGroupRecord.from_row(target_group)
    if target.is_goal and not patch.goal_target_provided and category.goal_target is None:
        raise HTTPException(400, "goalTarget is required for goal categories")
    try:
        c.execute("UPDATE categories SET group_id=? WHERE id=?", (patch.group_id, cat_id))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "cannot change the direction of a used category") from None
    if not target.is_goal:
        c.execute(
            "UPDATE categories SET goal_target=NULL, goal_status=NULL,"
            " goal_target_date=NULL WHERE id=?",
            (cat_id,),
        )
    return target.is_goal


def _update_category_fields(c: DatabaseConnection, cat_id: int, patch: CategoryPatch) -> None:
    if patch.keywords is not None:
        c.execute("UPDATE categories SET keywords=? WHERE id=?", (patch.keywords, cat_id))
    if patch.archived is not None:
        c.execute(
            "UPDATE categories SET archived=? WHERE id=?",
            (1 if patch.archived else 0, cat_id),
        )


def _update_goal_fields(
    c: DatabaseConnection,
    cat_id: int,
    patch: CategoryPatch,
    *,
    allowed: bool,
) -> None:
    if not allowed:
        return
    if patch.goal_target is not None:
        c.execute(
            "UPDATE categories SET goal_target=?,"
            " goal_status=COALESCE(goal_status, 'active') WHERE id=?",
            (patch.goal_target, cat_id),
        )
    if patch.goal_target_date_provided:
        c.execute(
            "UPDATE categories SET goal_target_date=? WHERE id=?",
            (patch.goal_target_date or None, cat_id),
        )
    if patch.goal_status is not None:
        if patch.goal_status is GoalStatus.ARCHIVED:
            raise HTTPException(400, "goalStatus must be 'active' or 'achieved'")
        c.execute("UPDATE categories SET goal_status=? WHERE id=?", (patch.goal_status, cat_id))


@router.post("/{cat_id}/archive-goal")
def archive_goal(
    cat_id: int,
    _body: ArchiveGoalBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Close a goal without rewriting its allocations or purchase history."""
    uid = user.id
    c = conn()
    try:
        row = _owned_category(c, cat_id, uid)
        if not row or not row.is_goal:
            raise HTTPException(404, "goal not found")
        c.execute(
            "UPDATE categories SET archived=1, goal_status=? WHERE id=?",
            (GoalStatus.ARCHIVED, cat_id),
        )
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@router.delete("/{cat_id}")
def delete_category(
    cat_id: int,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """
    Handle Deleting a category never shifts anything: its transactions are left.

    uncategorized and its budgets are removed by FK cascade.

    Moving the transactions somewhere instead is what /merge is for. Delete used
    to take a reassignTo, which was the same move without the same-kind check
    merge enforces — so the income/expense invariant was one API call from being
    bypassed. There is now exactly one path that moves transactions.
    """
    uid = user.id
    c = conn()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        begin_write(c)
        if not _owned_category(c, cat_id, uid):
            raise HTTPException(404, "category not found")
        if c.execute("SELECT 1 FROM splits WHERE category_id=? LIMIT 1", (cat_id,)).fetchone():
            raise HTTPException(409, "category is used by transaction splits; merge it first")
        if c.execute(
            "SELECT 1 FROM transactions WHERE category_id=? AND transfer_id IS NOT NULL LIMIT 1",
            (cat_id,),
        ).fetchone():
            raise HTTPException(409, "category is used by budget transfers; merge it first")
        if any(r.category == cat_id for r in load_engine(c, uid).document.rules):
            raise HTTPException(409, "Reassign this category in Rules first.")
        c.execute("DELETE FROM categories WHERE id=?", (cat_id,))
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@router.post("/reorder")
def reorder_categories(
    body: Reorder,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """Handle reorder categories."""
    uid = user.id
    c = conn()
    try:
        known = {
            row_int(r, "id")
            for r in c.execute(
                "SELECT c.id FROM categories c JOIN category_groups g ON g.id = c.group_id"
                " WHERE g.user_id=?",
                (uid,),
            )
        }
        if set(body.ids) != known:
            raise HTTPException(400, "ids must list every existing category exactly once")
        for sort, cid in enumerate(body.ids, 1):
            c.execute("UPDATE categories SET sort=? WHERE id=?", (sort, cid))
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


def _combine_budgets(c: DatabaseConnection, source: int, target: int) -> None:
    rows = c.execute(
        "SELECT year,month,amount FROM budgets WHERE category_id IN (?,?)", (source, target)
    )
    cells = [(row_int(r, "year"), row_int(r, "month"), row_int(r, "amount")) for r in rows]
    result = json.loads(monori_mfk.calculate(json.dumps({"combine": cells})))
    if "error" in result:
        raise HTTPException(422, result["error"]["code"])
    merged = TypeAdapter(dict[str, int]).validate_python(result["value"])
    for period, amount in merged.items():
        if abs(amount) > MAX_MONEY:
            raise HTTPException(422, "merged budget exceeds the application money range")
        c.execute(
            "INSERT INTO budgets (category_id,year,month,amount) VALUES (?,?,?,?)"
            " ON CONFLICT (category_id,year,month) DO UPDATE SET amount=excluded.amount",
            (target, int(period[:4]), int(period[5:]), amount),
        )


@router.post("/{cat_id}/merge")
def merge_category(
    cat_id: int,
    body: MergeBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> OkResponse:
    """
    Combine a category into another: its transactions move to the target,.

    keywords are unioned, budgets are summed month by month, then the source.
    category is deleted. Summing matters: the spending moves across, so a
    dropped plan would read as a retroactive overspend on the target.

    Income and expense never mix: budgeting and analytics read the sign off the
    group kind, so a cross-kind merge would silently reinterpret the whole
    moved history.
    """
    uid = user.id
    c = conn()
    try:
        c.execute("PRAGMA foreign_keys=ON")
        begin_write(c)
        src = _owned_category(c, cat_id, uid)
        if not src:
            raise HTTPException(404, "category not found")
        if body.into == cat_id:
            raise HTTPException(400, "cannot merge a category into itself")
        dst = _owned_category(c, body.into, uid)
        if not dst:
            raise HTTPException(400, "unknown merge target")
        if src.type != dst.type:
            raise HTTPException(400, "cannot merge across income and expense")
        c.execute("UPDATE transactions SET category_id=? WHERE category_id=?", (body.into, cat_id))
        c.execute("UPDATE splits SET category_id=? WHERE category_id=?", (body.into, cat_id))
        c.execute(
            "UPDATE categories SET keywords=? WHERE id=?",
            (_merge_keywords(dst.keywords, src.keywords), body.into),
        )
        _combine_budgets(c, cat_id, body.into)
        if any(r.category == cat_id for r in load_engine(c, uid).document.rules):
            raise HTTPException(409, "Reassign this category in Rules first.")
        c.execute("DELETE FROM categories WHERE id=?", (cat_id,))
        c.commit()
        return OkResponse(ok=True)
    finally:
        c.close()


@pydantic_dataclass(config=_CONFIG)
class HistoryRequest:
    """Without a preview token, this operation is read-only."""

    token: str | None = None
    overwrite: bool = False
    include_conflicts: bool = Field(default=False, alias="includeConflicts")


@pydantic_dataclass(config=_CONFIG)
class HistoryConflict:
    """One transaction also matched by other active rules."""

    id: int
    description: str
    categories: list[str]
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class HistoryPreview:
    """Matching transactions grouped by current assignment."""

    token: str
    uncategorized: int
    other: int
    current: int
    conflicts: list[HistoryConflict]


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
    for row in c.execute(
        "SELECT t.id, CAST(t.uid AS TEXT) AS uid, t.description, t.category_id, t.amount,"
        " t.date, t.bank_category, t.mcc, t.account_id, t.source, t.comment FROM transactions t"
        " JOIN accounts a ON a.id=t.account_id WHERE a.user_id=? AND t.hidden=0"
        " AND t.transfer_id IS NULL AND t.amount * ? > 0"
        " AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.transaction_id=t.id)"
        " AND NOT EXISTS (SELECT 1 FROM refund_links r"
        " WHERE r.original_tx_id=t.id OR r.refund_tx_id=t.id)"
        " ORDER BY t.id",
        (uid, sign),
    ):
        description = row_str(row, "description")
        normalized = description.lower()
        if not any(word in normalized for word in words):
            continue
        tx = row_int(row, "id")
        matches[tx] = row_optional_int(row, "category_id")
        facts = Facts(
            description,
            row_int(row, "amount"),
            row_str(row, "date"),
            row_str(row, "bank_category"),
            row_str(row, "mcc"),
            row_int(row, "account_id"),
            row_str(row, "source"),
            row_str(row, "comment"),
        )
        hits = engine.hits(facts)
        others = [cid for cid, keys in rules.items() if any(key in normalized for key in keys)]
        if hits and hits[0].category != category.id and hits[0].category not in others:
            others.insert(0, hits[0].category)
        if others:
            conflicts[tx] = HistoryConflict(
                tx, description, [names[k] for k in others], matches[tx]
            )
        digest.update(_KEYWORD_ROW.dump_json((row_str(row, "uid"), tx, matches[tx], facts, others)))
    return matches, conflicts, digest.hexdigest()


@router.post("/{cat_id}/keyword-history")
def keyword_history(
    cat_id: int, body: HistoryRequest, user: Annotated[AuthenticatedUser, Depends(current_user)]
) -> HistoryPreview:
    """Preview saved keywords or apply a confirmed, unchanged selection."""
    c = conn()
    try:
        if body.token is not None:
            begin_write(c)
        else:
            begin_ledger_read(c, user.id)
        category = _owned_category(c, cat_id, user.id)
        if category is None:
            if body.token is not None:
                raise HTTPException(409, "Category changed. Preview the history again.")
            raise HTTPException(404, "category not found")
        matches, conflicts, token = _history_matches(c, user.id, category)
        assignments = list(matches.values())
        current = assignments.count(cat_id)
        empty = assignments.count(None)
        preview = HistoryPreview(
            token, empty, len(matches) - current - empty, current, list(conflicts.values())
        )
        if body.token is not None:
            if body.token != token:
                c.rollback()
                raise HTTPException(409, "Matches changed. Preview the history again.")
            updates = [
                (cat_id, tx)
                for tx, old in matches.items()
                if (body.include_conflicts or tx not in conflicts)
                and (old is None or (body.overwrite and old != cat_id))
            ]
            if updates:
                c.executemany("UPDATE transactions SET category_id=? WHERE id=?", updates)
            c.commit()
        return preview
    finally:
        c.close()
