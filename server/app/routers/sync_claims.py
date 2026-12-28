# Copyright (c) 2026
"""Freeze manual source mappings and claim or resume exclusive sync runs."""

import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException

from monori.server.app import db as dbmod
from monori.server.app import sync_lease, sync_schedule
from monori.server.app.card_routing import card_routes
from monori.server.app.connectors import base as connectors
from monori.server.app.connectors.periods import SyncCapabilities
from monori.server.app.domain_types import ConnectionStatus
from monori.server.app.routers import manual_sync, sync_progress
from monori.server.app.routers import sync_runtime as runtime
from monori.server.app.routers.connection_context import (
    ConnectionRow,
    LinkedAccount,
    SyncContext,
    decrypt_connection,
)
from monori.server.app.routers.connections_models import (
    ManualQuestion,
    SmsBody,
)
from monori.server.app.routers.sync_receipts import _progress, _recover_request


def _selected_accounts(
    row: ConnectionRow, accounts: list[LinkedAccount], body: manual_sync.ManualBody | None
) -> list[LinkedAccount]:
    """
    Resolve a local account only within this owner's authenticated T-Bank connection.
    """
    if body is None or body.account_id is None:
        return accounts
    if row.bank != "tbank":
        raise HTTPException(422, "account selection unavailable")
    for account in accounts:
        if account.id == body.account_id:
            return [account]
    raise HTTPException(404, "linked account not found")


def _fingerprint(ids: list[int], generations: dict[int, str], cards: dict[str, set[int]]) -> str:
    scope = (
        [generations[account] for account in ids],
        {tail: sorted(owners) for tail, owners in cards.items()},
    )
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def _freeze_sources(
    context: SyncContext,
    accounts: list[LinkedAccount],
    caps: SyncCapabilities,
    choice: manual_sync.ManualBody,
) -> runtime.ManualRun:
    """Allocate generations under the write lock, then release it before browser I/O."""
    c, uid, cid = context.connection, context.user_id, context.row.id
    dbmod.begin_write(c)
    current = runtime.load(c, cid, uid)
    if (
        current.credentials_encrypted != context.row.credentials_encrypted
        or current.bank != context.row.bank
        or current.kind != context.row.kind
        or runtime.bindings(runtime.linked_accounts(c, cid, uid)) != runtime.bindings(accounts)
    ):
        raise HTTPException(409, "connection changed; restart sync")
    token = sync_lease.claim(c, cid)
    context.session = decrypt_connection(current.session_encrypted)
    generations = runtime.generations(context)
    selected = _selected_accounts(current, accounts, choice)
    for account in selected:
        if account.id not in generations:
            generations[account.id] = str(uuid4())
            c.execute(
                "INSERT INTO sync_sources (account_id,user_id,connection_id,generation)"
                " VALUES (?,?,?,?)",
                (account.id, uid, cid, generations[account.id]),
            )
    cards = card_routes(c, uid).bindings
    ids = [account.id for account in selected]
    fingerprint = _fingerprint(ids, generations, cards)
    sources = manual_sync.Sources(uid, cid, ids, fingerprint)
    _reserve_choice(context, sources, current, choice, caps)
    choice.key = choice.key or uuid4()
    saved = manual_sync.resolve(c, sources, choice, caps)
    run = runtime.ManualRun(
        token=token,
        deliveries=saved.deliveries(sources),
        multi_window=saved.parts is not None,
        bindings=runtime.bindings(accounts),
        cards=cards,
        generations=generations,
        intent=choice,
    )
    _recover_request(context, run)
    if len(run.periods) < len(run.deliveries):
        sync_progress.start(c, sources, choice.key, run.token, _progress(run))
    c.commit()
    return run


def _expire_questions(context: SyncContext) -> None:
    owner = (context.user_id, context.row.id)
    c, cid = context.connection, context.row.id
    now = runtime.monotonic()
    for identity, old in list(runtime.manual_runs.items()):
        expired = old.deadline is not None and old.deadline <= now
        if expired or (identity == owner and sync_lease.owner(c, cid) != old.token):
            del runtime.manual_runs[identity]
            if old.deadline is not None and old.key is not None:
                runtime.get_runner().discard_question(identity[1], old.key)


def _mapping_changed(
    context: SyncContext, accounts: list[LinkedAccount], current: runtime.ManualRun
) -> bool:
    return (
        current.bindings != runtime.bindings(accounts)
        or current.generations != runtime.generations(context)
        or current.cards != card_routes(context.connection, context.user_id).bindings
        or context.row.pending_account_id != current.deliveries[len(current.periods)].account_id
        or context.row.status != ConnectionStatus.AWAITING_SMS
    )


def _resume_question(
    context: SyncContext, accounts: list[LinkedAccount], choice: SmsBody
) -> runtime.ManualRun:
    owner = (context.user_id, context.row.id)
    c, cid = context.connection, context.row.id
    manual_sync.require_enabled()
    current = runtime.manual_runs.get(owner)
    if (
        current is None
        or current.key is None
        or current.deadline is None
        or current.key.challenge_id != choice.challenge_id
    ):
        raise HTTPException(409, "no matching challenge")
    current.require_enabled()
    if _mapping_changed(context, accounts, current):
        del runtime.manual_runs[owner]
        sync_lease.release(c, cid, current.token)
        c.commit()
        runtime.get_runner().discard_question(cid, current.key)
        raise HTTPException(409, "account mapping changed; restart sync")
    dbmod.begin_write(c)
    sync_lease.renew(c, cid, current.token)
    sync_progress.stage(c, current.token, "running")
    c.commit()
    current.question = None
    current.deadline = None
    return current


def _claim_manual(
    context: SyncContext, accounts: list[LinkedAccount], choice: manual_sync.ManualBody | SmsBody
) -> runtime.ManualRun | ManualQuestion:
    owner = (context.user_id, context.row.id)
    with runtime.manual_lock:
        runtime.require_legacy_idle(owner, scheduled=context.scheduled)
        _expire_questions(context)
        active = runtime.manual_runs.get(owner)
        if isinstance(choice, manual_sync.ManualBody):
            caps = manual_sync.capabilities(
                choice, context.row.bank, context.row.kind, len(accounts)
            )
            if active is not None:
                if (
                    choice.key is not None
                    and active.intent == choice
                    and active.question is not None
                    and active.deadline is not None
                ):
                    active.require_enabled()
                    runtime.check_current(context, active)
                    return active.question
                raise HTTPException(409, "manual sync already active")
            run = _freeze_sources(context, accounts, caps, choice)
            runtime.legacy_runs.pop(owner, None)
            runtime.legacy_previews.pop(owner, None)
            runtime.manual_runs[owner] = run
            return run
        return _resume_question(context, accounts, choice)


def _require_schedule(row: ConnectionRow) -> None:
    if not sync_schedule.enabled():
        raise HTTPException(409, "scheduled sync disabled")
    if not connectors.get_connector_class(row.bank, row.kind).scheduled_session:
        raise HTTPException(409, "connector requires manual sync")


def _reserve_choice(
    context: SyncContext,
    sources: manual_sync.Sources,
    current: ConnectionRow,
    choice: manual_sync.ManualBody,
    caps: SyncCapabilities,
) -> None:
    c, cid = context.connection, context.row.id
    if context.scheduled:
        if (
            choice.key is None
            or not context.session
            or current.status != ConnectionStatus.CONNECTED
        ):
            raise HTTPException(409, "confirmation required")
        _require_schedule(current)
        sync_schedule.reserve(c, sources, choice.key, caps.timezone.key)
    elif (
        choice.key is not None
        and c.execute(
            "SELECT 1 FROM sync_schedules WHERE connection_id=? AND slot_key=?"
            " AND outcome='retry_wait'",
            (cid, str(choice.key)),
        ).fetchone()
        is not None
    ):
        raise HTTPException(409, "scheduled retry pending")


def _require_account_refs(row: ConnectionRow, accounts: list[LinkedAccount]) -> None:
    """Prevent a missing account reference from routing the default feed to another account."""
    try:
        cls = connectors.get_connector_class(row.bank, row.kind)
    except connectors.ConnectorError:
        return
    if not any(p.required for p in getattr(cls, "account_params", [])):
        return
    unset = [a.name for a in accounts if not (a.bank_ref or "").strip()]
    if unset:
        raise HTTPException(400, f"these accounts need a bank account id before syncing: {unset}")
