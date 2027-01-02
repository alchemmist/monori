# Copyright (c) 2026
"""Transactional notification staging and bounded, best-effort APNs delivery."""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from time import time
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from monori.server.app import apns, crypto, db
from monori.server.app.db_records import row_int, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.deps import conn

log = logging.getLogger(__name__)
RETRY_DELAYS = (60, 300, 300)


def provider(request: Request) -> apns.Provider | None:
    """Use only the active API lifespan's configuration, never a demo database."""
    value = getattr(request.state, "apns", None)
    return value if isinstance(value, apns.Provider) and not db.demo_scope.get() else None


def stage(
    c: DatabaseConnection,
    request: Request,
    event: Literal["announcement", "recurring_reminder"],
    recipient: str | int,
) -> None:
    """Queue only existing subscriptions in the event transaction, once per event type."""
    sender = provider(request)
    if sender is None:
        return
    now = int(time())
    c.execute(
        "INSERT INTO push_outbox(registration,event,batch,attempts,available,expires)"
        " SELECT registration,?,?,0,?,? FROM push_devices WHERE environment=? AND topic=?"
        " AND (user_id=? OR user_id IN (SELECT user_id FROM announcement_inbox"
        " WHERE announcement_id=?))"
        " ON CONFLICT(registration,event) DO UPDATE SET batch=excluded.batch,attempts=0,"
        " available=excluded.available,expires=excluded.expires",
        (
            event,
            uuid4().hex,
            now,
            now + 3600,
            sender.environment,
            sender.topic,
            recipient if event == "recurring_reminder" else None,
            recipient if event == "announcement" else None,
        ),
    )


def deliver(sender: apns.Provider, transport: httpx.BaseTransport) -> bool:
    """Reserve one attempt atomically. Never hold the write lock across network I/O."""
    now = int(time())
    with closing(conn()) as c:
        job = c.execute(
            "SELECT o.registration,o.event,o.batch,o.attempts,o.expires,d.encrypted"
            " FROM push_outbox o JOIN push_devices d ON d.registration=o.registration"
            " WHERE available<=? AND environment=? AND topic=? ORDER BY available LIMIT 1",
            (now, sender.environment, sender.topic),
        ).fetchone()
        if job is None:
            return False
        key = tuple(row_str(job, field) for field in ("registration", "event", "batch"))
        attempts = row_int(job, "attempts")
        if attempts >= len(RETRY_DELAYS) or row_int(job, "expires") <= now:
            c.execute("DELETE FROM push_outbox WHERE registration=? AND event=? AND batch=?", key)
            c.commit()
            return True
        claimed = c.execute(
            "UPDATE push_outbox SET available=?, attempts=attempts+1"
            " WHERE registration=? AND event=? AND batch=? AND attempts=?",
            (now + RETRY_DELAYS[attempts], *key, attempts),
        ).rowcount
        c.commit()
    if not claimed:
        return True
    return _send_claimed(sender, transport, key, attempts, row_str(job, "encrypted"))


def _send_claimed(
    sender: apns.Provider,
    transport: httpx.BaseTransport,
    key: tuple[str, ...],
    attempts: int,
    encrypted: str,
) -> bool:
    value = crypto.decrypt(encrypted.encode())
    token = value and value.get("token")
    if not isinstance(token, str):
        return True
    result = sender.send(transport, token, key[1])
    if result == apns.Result.RETRY and attempts + 1 < len(RETRY_DELAYS):
        return True
    with closing(conn()) as c:
        if result == apns.Result.REVOKED:
            c.execute(
                "DELETE FROM push_devices WHERE registration=? AND encrypted=?", (key[0], encrypted)
            )
        c.execute("DELETE FROM push_outbox WHERE registration=? AND event=? AND batch=?", key)
        c.commit()
    if result != apns.Result.SENT:
        log.warning("APNs delivery ended: %s", result)
    return True


def _loop(sender: apns.Provider, stop: threading.Event) -> None:
    worker_id = threading.get_ident()

    def other_thread(record: logging.LogRecord) -> bool:
        return record.thread != worker_id

    loggers = [logging.getLogger(name) for name in ("hpack.hpack", "hpack.table")]
    for logger in loggers:
        logger.addFilter(other_thread)
    try:
        with httpx.HTTPTransport(http1=False, http2=True, trust_env=False) as transport:
            while not stop.is_set():
                try:
                    if deliver(sender, transport):
                        continue
                except Exception:
                    log.exception("APNs worker interrupted", exc_info=RuntimeError("Redacted"))
                stop.wait(5)
    finally:
        for logger in loggers:
            logger.removeFilter(other_thread)


@asynccontextmanager
async def worker() -> AsyncIterator[apns.Provider | None]:
    """Start at most one consumer per API process, and none by default."""
    sender = apns.configure()
    if sender is None:
        yield None
        return
    stop = threading.Event()
    thread = threading.Thread(target=_loop, args=(sender, stop), daemon=True)
    thread.start()
    try:
        yield sender
    finally:
        stop.set()
        await run_in_threadpool(thread.join, 6)
