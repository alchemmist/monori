# Copyright (c) 2026
"""Provide backend functionality."""

import json
from collections.abc import Iterable, Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.card_routing import CardRoutes, card_digits, card_routes
from monori.server.app.db import begin_write
from monori.server.app.db_records import db_optional_str, row_int
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn
from monori.server.app.domain_types import TransactionSource
from monori.server.app.importer import (
    ImportRow,
    ParseError,
    masked_card,
    parse_statement,
    tx_hash,
)
from monori.server.app.ingest import commit_rows, existing_hash_counts, predict_action
from monori.server.app.routers.imports_models import (
    CommitBody,
    CommitRow,
    DuplicateBody,
    DuplicatesResponse,
    ImportBody,
    ImportCommitResponse,
    ImportPrediction,
    ImportPreviewResponse,
    ImportRowResponse,
    ParseErrorResponse,
    WorkbookAccountSlotResponse,
    WorkbookBatchResponse,
    WorkbookCommitResponse,
    WorkbookParseErrorResponse,
    WorkbookPreviewResponse,
)
from monori.server.app.rules import Engine, load_engine
from monori.server.app.transfer_service import detect
from monori.server.app.workbook.apply import apply_workbook, budget_conflicts
from monori.server.app.workbook.limits import validate_workbook_archive
from monori.server.app.workbook.models import (
    ACCOUNT_MAPPING_ADAPTER,
    ParsedWorkbook,
    WorkbookAccountSlot,
    WorkbookParseError,
    WorkbookTransaction,
)
from monori.server.app.workbook.parser import account_slot, parse_workbook
from monori.server.app.workbook.sheet_values import DEFAULT_CURRENCY, WorkbookError
from monori.server.app.workbook.upload import MAX_REQUEST_BYTES, workbook_upload

router = APIRouter(prefix="/api/import", tags=["import"])


def _connection() -> DatabaseConnection:
    """Return the shared database interface for either configured backend."""
    return conn()


MAX_STATEMENT_TEXT = 5_000_000
MAX_CARD_TAIL_DIGITS = 8


def _serialize_import_row(row: ImportRow) -> ImportRowResponse:
    return ImportRowResponse(
        date=row.date,
        amount=row.amount,
        description=row.description,
        bank_category=row.bank_category,
        mcc=row.mcc,
        card=masked_card(row.card),
        currency=row.currency,
        account_id=row.account_id,
        category_id=row.category_id,
        predicted_category_id=row.category_id,
        comment=row.comment,
        duplicate=row.duplicate,
        hash=row.hash,
    )


def _serialize_parse_error(error: ParseError) -> ParseErrorResponse:
    return ParseErrorResponse(line=error.line, error=error.error, raw=error.raw)


def _serialize_workbook_error(error: WorkbookParseError) -> WorkbookParseErrorResponse:
    return WorkbookParseErrorResponse(row=error.row, error=error.error)


def _owned_account(c: DatabaseConnection, account_id: int | None, uid: int) -> bool:
    return (
        account_id is not None
        and c.execute(
            "SELECT id FROM accounts WHERE id=? AND user_id=?",
            (account_id, uid),
        ).fetchone()
        is not None
    )


def _validate_import_categories(rules: Engine, rows: list[CommitRow]) -> None:
    """Check manual choices against the same active categories as automatic predictions."""
    for row in rows:
        if row.duplicate is not None and row.comment is None:
            raise HTTPException(409, "Reopen the original statement to refresh the import preview.")
        if row.category_id is None or row.automatic:
            continue
        _check_sign(rules.signs.get(row.category_id), row.amount)


def _detect_row_accounts(routes: CardRoutes, rows: list[ImportRow], fallback: int | None) -> None:
    """Leave conflicting or incompatible bindings for explicit review."""
    for row in rows:
        owners = routes.owners(card_digits(row.card))
        account_id = next(iter(owners), fallback)
        if (
            len(owners) <= 1
            and account_id is not None
            and routes.compatible(account_id, row.currency)
        ):
            row.account_id = account_id


def _review(c: DatabaseConnection, uid: int, rows: list[ImportRow]) -> None:
    """Re-evaluate both account-dependent parts of the review together."""
    rules = load_engine(c, uid)
    for row in rows:
        row.category_id, row.comment = predict_action(
            rules, row, row.account_id, TransactionSource.IMPORT
        )
    _mark_duplicates(c, rows)


def _mark_duplicates(c: DatabaseConnection, rows: list[ImportRow]) -> None:
    """Mark duplicate rows using each row's currently selected account."""
    candidates: dict[int, set[str]] = {}
    for row in rows:
        if row.account_id is not None:
            row.hash = tx_hash(row.account_id, row.date, row.amount, row.description)
            candidates.setdefault(row.account_id, set()).add(row.hash)
    existing_by_account = {
        aid: existing_hash_counts(c, aid, keys) for aid, keys in candidates.items()
    }
    seen_in_batch: dict[tuple[int, str], int] = {}
    for row in rows:
        account_id = row.account_id
        if account_id is None:
            row.duplicate = False
            continue
        existing = existing_by_account[account_id]
        key = (account_id, row.hash)
        n_batch = seen_in_batch.get(key, 0)
        row.duplicate = existing.get(row.hash, 0) > n_batch
        seen_in_batch[key] = n_batch + 1


@router.post("/preview")
def import_preview(
    body: ImportBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> ImportPreviewResponse:
    """Handle import preview."""
    uid = user.id
    if len(body.text) > MAX_STATEMENT_TEXT:
        raise HTTPException(413, "statement is too large")
    c = _connection()
    try:
        rows, errors = parse_statement(body.text)
        _detect_row_accounts(card_routes(c, uid), rows, body.account_id)
        _review(c, uid, rows)
        return ImportPreviewResponse(
            rows=[_serialize_import_row(row) for row in rows],
            errors=[_serialize_parse_error(error) for error in errors],
        )
    finally:
        c.close()


@router.post("/duplicates")
def import_duplicates(
    body: DuplicateBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> DuplicatesResponse:
    """Re-check preview rows after the user manually changes their accounts."""
    uid = user.id
    c = _connection()
    try:
        routes = card_routes(c, uid)
        rows = [row.to_import(routes, row.account_id) for row in body.rows]
        _review(c, uid, rows)
        return DuplicatesResponse(
            duplicates=[row.duplicate for row in rows],
            predictions=[
                ImportPrediction(category_id=row.category_id, comment=row.comment) for row in rows
            ],
        )
    finally:
        c.close()


@router.post("/commit")
def import_commit(
    body: CommitBody,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> ImportCommitResponse:
    """Serialize review validation, multiplicity checks and writes in one transaction."""
    uid = user.id
    c = _connection()
    try:
        begin_write(c)
        routes = card_routes(c, uid)
        if body.account_id is not None and body.account_id not in routes.currencies:
            raise HTTPException(400, "unknown account")
        rules = load_engine(c, uid)
        _validate_import_categories(rules, body.rows)
        grouped: dict[int, list[ImportRow]] = {}
        for r in body.rows:
            account_id = body.account_id if body.account_id is not None else r.account_id
            if account_id is None:
                raise HTTPException(400, "every import row needs an account")
            if not r.currency:
                raise HTTPException(400, "Statement currency is required before importing")
            row = r.to_import(routes, account_id)
            if r.automatic:
                prediction = predict_action(rules, row, account_id, TransactionSource.IMPORT)
                if prediction != (r.category_id, r.comment):
                    raise HTTPException(
                        409, "Import predictions changed. Refresh and review before importing."
                    )
                row.comment = prediction[1]
            grouped.setdefault(account_id, []).append(row)
        inserted = skipped = 0
        for account_id, rows in grouped.items():
            added, ignored = commit_rows(c, account_id, rows, source=TransactionSource.IMPORT)
            inserted += added
            skipped += ignored
        merged, suggested = detect(c, uid)
        c.commit()
        return ImportCommitResponse(
            inserted=inserted,
            skipped=skipped,
            transfers_merged=len(merged),
            transfers_suggested=len(suggested),
        )
    finally:
        c.close()


def _account_slots(transactions: Iterable[WorkbookTransaction]) -> list[WorkbookAccountSlot]:
    """
    Handle What the user has to map: one entry per card marker per currency. Splitting.

    by currency is what makes a foreign-currency migration impossible to get.
    wrong — a USD slot can only be pointed at a USD account, so a user without
    one has nothing to pick and the import stays blocked until they make it.
    """
    slots: dict[str, WorkbookAccountSlot] = {}
    for row in transactions:
        key = account_slot(row)
        previous = slots.get(key)
        slots[key] = WorkbookAccountSlot(
            key=key,
            marker=row.marker,
            currency=row.currency or DEFAULT_CURRENCY,
            transactions=1 if previous is None else previous.transactions + 1,
        )
    return sorted(slots.values(), key=lambda slot: (slot.currency, slot.marker))


def _workbook_preview_summary(
    parsed: ParsedWorkbook,
    conflicts: int = 0,
) -> WorkbookPreviewResponse:
    by_year: dict[str, int] = {}
    for row in parsed.transactions:
        year = row.date[:4]
        by_year[year] = by_year.get(year, 0) + 1
    return WorkbookPreviewResponse(
        groups=len(parsed.groups),
        categories=len(parsed.categories),
        transactions=len(parsed.transactions),
        transactions_by_year=dict(sorted(by_year.items())),
        budget_cells=len(parsed.budgets),
        account_slots=[
            WorkbookAccountSlotResponse(
                key=slot.key,
                marker=slot.marker,
                currency=slot.currency,
                transactions=slot.transactions,
            )
            for slot in _account_slots(parsed.transactions)
        ],
        warnings=list(parsed.warnings),
        errors=[_serialize_workbook_error(error) for error in parsed.errors],
        budget_conflicts=conflicts,
    )


def _parse_or_400(data: bytes) -> ParsedWorkbook:
    try:
        validate_workbook_archive(data)
        return parse_workbook(data)
    except (WorkbookError, ValidationError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _preview_workbook(data: bytes, uid: int) -> WorkbookPreviewResponse:
    parsed = _parse_or_400(data)
    c = _connection()
    try:
        conflicts = budget_conflicts(c, uid, parsed.budgets)
    finally:
        c.close()
    return _workbook_preview_summary(parsed, conflicts)


def _reject_currency_mismatch(
    c: DatabaseConnection,
    slots: Mapping[str, WorkbookAccountSlot],
    marker_map: Mapping[str, int],
) -> None:
    """
    Handle An amount is only meaningful on an account held in the same currency:.

    putting 95.78 USD on a ruble account would silently record 95 rubles 78.
    kopecks. The UI already only offers matching accounts; this is the same rule
    enforced where it cannot be clicked around.
    """
    ids = sorted(set(marker_map.values()))
    held = {
        row_int(r, "id"): (db_optional_str(r["currency"], "currency") or DEFAULT_CURRENCY).upper()
        for r in c.execute(
            "SELECT id, currency FROM accounts WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        )
    }
    for key, slot in slots.items():
        account_id = marker_map[key]
        currency = held.get(account_id, DEFAULT_CURRENCY)
        if currency != slot.currency:
            where = slot.marker or "rows with no card number"
            raise HTTPException(
                400,
                f"{where}: {slot.currency} rows cannot be imported into a"
                f" {currency} account — create an account in {slot.currency} first",
            )


def _remember_markers(
    c: DatabaseConnection,
    slots: Mapping[str, WorkbookAccountSlot],
    marker_map: Mapping[str, int],
) -> int:
    """
    Bind each slot's card marker to the account it was mapped onto, so the next.

    statement import or sync routes those cards without asking. Tails are only.
    appended — whatever the account already has stays, and a marker with no
    digits (the unmarked-rows slot) binds nothing.
    """
    bound = 0
    for key, slot in slots.items():
        digits = "".join(ch for ch in slot.marker if ch.isdigit())
        if not digits or len(digits) > MAX_CARD_TAIL_DIGITS:
            continue
        account_id = marker_map[key]
        tails = _read_tails(c, account_id)
        if digits in tails:
            continue
        tails.append(digits)
        c.execute("UPDATE accounts SET card_tails=? WHERE id=?", (",".join(tails), account_id))
        bound += 1
    return bound


def _commit_workbook(
    data: bytes,
    uid: int,
    mapping: str,
    budget_policy: str,
    *,
    remember: bool,
) -> WorkbookCommitResponse:
    parsed = _parse_or_400(data)
    marker_map, slots = _account_mapping(mapping, parsed)
    c = _connection()
    try:
        begin_write(c)
        for account_id in set(marker_map.values()):
            if not _owned_account(c, account_id, uid):
                raise HTTPException(400, f"unknown account: {account_id}")
        _reject_currency_mismatch(c, slots, marker_map)
        result = apply_workbook(c, uid, parsed, marker_map, budget_policy)
        card_tails_bound = _remember_markers(c, slots, marker_map) if remember else 0
        c.commit()
        return WorkbookCommitResponse(
            groups_created=result.groups_created,
            categories_created=result.categories_created,
            inserted=result.inserted,
            skipped=result.skipped,
            batches=[
                WorkbookBatchResponse(
                    account_id=batch.account_id,
                    batch_id=batch.batch_id,
                    inserted=batch.inserted,
                )
                for batch in result.batches
            ],
            budgets_written=result.budgets_written,
            budgets_skipped=result.budgets_skipped,
            warnings=[*parsed.warnings, *result.warnings],
            errors=[_serialize_workbook_error(error) for error in parsed.errors],
            card_tails_bound=card_tails_bound,
        )
    finally:
        c.close()


@router.post("/workbook/preview", max_body_size=MAX_REQUEST_BYTES, form_limits={"max_files": 1})
async def workbook_preview(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    data: Annotated[bytes, Depends(workbook_upload)],
) -> WorkbookPreviewResponse:
    """Handle workbook preview."""
    return await run_in_threadpool(_preview_workbook, data, user.id)


@router.post("/workbook/commit", max_body_size=MAX_REQUEST_BYTES, form_limits={"max_files": 1})
async def workbook_commit(
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    data: Annotated[bytes, Depends(workbook_upload)],
    mapping: Annotated[str, Form()],
    *,
    budget_policy: Annotated[str, Form(alias="budgetPolicy")] = "overwrite",
    remember: Annotated[bool, Form()] = False,
) -> WorkbookCommitResponse:
    """Handle workbook commit."""
    if budget_policy not in ("overwrite", "skip"):
        raise HTTPException(400, "budgetPolicy must be overwrite or skip")
    return await run_in_threadpool(
        _commit_workbook,
        data,
        user.id,
        mapping,
        budget_policy,
        remember=remember,
    )


def _check_sign(sign: int | None, amount: int) -> None:

    if sign is None:
        raise HTTPException(400, "unknown category")
    if amount > 0 and sign != 1:
        raise HTTPException(400, "income transaction requires an income category")
    if amount < 0 and sign != -1:
        raise HTTPException(400, "expense transaction requires an expense category")


def _read_tails(c: DatabaseConnection, account_id: int) -> list[str]:

    row = c.execute("SELECT card_tails FROM accounts WHERE id=?", (account_id,)).fetchone()
    raw_tails = db_optional_str(row["card_tails"], "card_tails") if row is not None else None
    raw_tails = raw_tails or ""
    return [tail for tail in raw_tails.split(",") if tail]


def _account_mapping(
    mapping: str, parsed: ParsedWorkbook
) -> tuple[dict[str, int], dict[str, WorkbookAccountSlot]]:

    try:
        marker_map = ACCOUNT_MAPPING_ADAPTER.validate_json(mapping)
    except ValidationError as exc:
        raise HTTPException(400, "mapping must be a JSON object of slot -> accountId") from exc
    slots = {slot.key: slot for slot in _account_slots(parsed.transactions)}
    missing = sorted(k for k in slots if k not in marker_map)
    if missing:
        raise HTTPException(400, f"unmapped account slots: {missing}")

    return marker_map, slots
