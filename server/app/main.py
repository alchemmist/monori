# Copyright (c) 2026
"""Monori API. Money in/out of this API is integer kopecks everywhere."""

import contextlib
import logging
import os
import pathlib
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

import monori_mfk
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from opentelemetry.trace import get_current_span
from pydantic import TypeAdapter
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from monori.server.app import (
    apns,
    currencies,
    demo,
    live,
    load_trace,
    mcp_rules,
    mcp_server,
    mcp_tbank,
    pg_runtime,
    push,
    sync_schedule,
)
from monori.server.app.admin import record_api_usage
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.deps import (
    LIGHT_SNAPSHOT_TX_LIMIT,
    SnapshotResponse,
    begin_ledger_read,
    conn,
    snapshot,
)
from monori.server.app.routers import (
    accounts,
    admin,
    admin_sql,
    announcements,
    auth_router,
    budgets,
    categories,
    connections,
    dashboard,
    export,
    fns_receipts,
    groups,
    imports,
    mcp_access,
    oidc,
    onboarding,
    push_devices,
    recurring,
    rules,
    transaction_links,
    transactions,
    transfers,
)
from monori.server.fixtures.append import append


@contextlib.asynccontextmanager
async def lifespan(
    _app: FastAPI,
) -> AsyncIterator[dict[str, pg_runtime.Pool | apns.Provider | None]]:
    """Open a bounded pool only inside an active PostgreSQL API process."""
    url = os.environ.get("MONORI_DATABASE_URL")
    with pg_runtime.api_pool(url) if url else contextlib.nullcontext(None) as pool:
        async with _scheduler(), push.worker() as sender:
            yield {"monori_pool": pool, "apns": sender}


@contextlib.asynccontextmanager
async def _scheduler() -> AsyncIterator[None]:
    """Only explicitly configured API processes may poll for scheduled work."""
    if not sync_schedule.enabled():
        yield
        return
    stop = threading.Event()
    worker = threading.Thread(target=connections.schedule_loop, args=(stop,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        await run_in_threadpool(worker.join, 2)


app = FastAPI(lifespan=lifespan, title="monori", docs_url="/api-docs", redoc_url="/api-redoc")


app.add_api_route("/api/demo-data", append, methods=["POST"], dependencies=[Depends(live.identify)])
app.add_api_route("/api/auth/demo", demo.start, methods=["POST"])
app.include_router(auth_router.router)
app.include_router(dashboard.router)
app.include_router(oidc.router)
app.include_router(onboarding.router)


app.include_router(admin.router)
app.include_router(admin_sql.router)
app.include_router(announcements.router)
app.include_router(push_devices.router)


@app.middleware("http")
async def count_feature_usage(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Share the pool for startup reads, not background workers or arbitrary writes."""
    if request.url.path != "/api/auth/demo" and request.headers.get("authorization", "").startswith(
        "Bearer demo."
    ):
        return await demo.dispatch(request, call_next)
    pool = getattr(request.state, "monori_pool", None)
    with pg_runtime.request_pool(pool if load_trace.is_startup_read(request) else None):
        return await _usage(request, call_next)


async def _usage(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)

    if request.url.path in {"/api/changes", "/api/performance/budget"}:
        return response
    user_id = getattr(request.state, "financial_user", None)
    if (
        user_id is not None
        and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and response.status_code in range(200, 300)
    ):
        live.publish(user_id, request.headers.get("x-monori-tab", ""))

    with contextlib.suppress(Exception), load_trace.stage("usage.record"):
        await run_in_threadpool(
            record_api_usage,
            request.url.path,
            request.headers.get("authorization"),
        )
    return response


app.middleware("http")(load_trace.trace_load)


@app.post("/api/performance/budget")
def budget_performance(
    _user: Annotated[AuthenticatedUser, Depends(current_user)],
    paint: Annotated[int, Query(ge=0, le=120000)],
    wasm: Annotated[int, Query(ge=0, le=120000)],
    grid: Annotated[int, Query(ge=0, le=120000)],
    fetch: Annotated[int, Query(ge=0, le=120000)],
) -> Response:
    """Attach bounded, untrusted browser durations to the page trace."""
    span = get_current_span()
    for key, value in (("paint", paint), ("wasm", wasm), ("grid", grid), ("fetch", fetch)):
        span.set_attribute(f"browser.{key}_ms", value)
    logging.getLogger("uvicorn.error").info(
        "monori_load trace_id=%032x paint_ms=%d wasm_ms=%d grid_ms=%d fetch_ms=%d",
        span.get_span_context().trace_id,
        paint,
        wasm,
        grid,
        fetch,
    )
    return Response(status_code=204)


STATIC_DIR = pathlib.Path(os.environ.get("MONORI_STATIC_DIR", "server/static"))


def _serve_spa(base: pathlib.Path, path: str) -> FileResponse:
    """
    Serve a file from ``base`` if the request maps to one inside it, else the.

    SPA index. The untrusted path is resolved (``..`` and symlinks collapsed).
    and must stay strictly under ``base`` before the file is opened, so absolute
    paths or traversal escaping ``base`` are rejected.
    """
    root = base.resolve()
    relative = pathlib.PurePosixPath(path)
    if path and not relative.is_absolute() and ".." not in relative.parts:
        target = root.joinpath(*relative.parts).resolve()
        if target.is_relative_to(root) and target.is_file():
            return FileResponse(str(target))
    return FileResponse(str(root / "index.html"))


for _router in (
    accounts.router,
    groups.router,
    categories.router,
    rules.router,
    fns_receipts.router,
    transaction_links.router,
    transactions.router,
    transfers.router,
    budgets.router,
    imports.router,
    recurring.router,
    connections.router,
    export.router,
):
    app.include_router(_router, dependencies=[Depends(live.identify)])


app.get("/api/changes")(live.changes)
app.get("/api/currencies")(currencies.catalog)


SNAPSHOT_MEDIA = "application/vnd.monori.snapshot"


@app.get("/api/snapshot", response_model=SnapshotResponse)
def get_snapshot(
    request: Request,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
    *,
    light: bool = False,
    limit: Annotated[int, Query(ge=1, le=5000)] = LIGHT_SNAPSHOT_TX_LIMIT,
) -> SnapshotResponse | Response:
    """
    Everything the app needs to render. ``light=1`` caps the transactions at the.

    newest ``limit`` rows so first paint doesn't wait on years of history; the.
    client fills the rest in the background over ``GET /api/transactions``.
    ``transactionsTotal`` always reports the full count. ``limit`` is bounds-
    checked whenever it is present, but only takes effect together with ``light``.
    """
    headers = {
        "X-Monori-Cursor": live.revision(user.id).cursor,
        "Cache-Control": "private, no-store",
        "Vary": "Accept",
    }
    binary = light and request.headers.get("accept") == SNAPSHOT_MEDIA
    c = conn()
    try:
        with load_trace.stage("db.snapshot"):
            if binary:
                headers["X-Monori-Ledger"] = begin_ledger_read(c, user.id)
            state = snapshot(c, user.id, tx_limit=limit if light else None)
    finally:
        c.close()
    if binary:
        metadata = TypeAdapter(SnapshotResponse).dump_json(
            state, by_alias=True, exclude={"transactions"}
        )
        page = monori_mfk.ledger_page(state.transactions_total, state.transactions[::-1])
        frame = b"MFKS" + len(metadata).to_bytes(4, "little") + metadata + page
        return Response(frame, media_type=SNAPSHOT_MEDIA, headers=headers)
    response.headers.update(headers)
    return state


app.include_router(mcp_access.router)
for _financial in (accounts, groups, categories, transactions, transfers, budgets, imports):
    mcp_server.finance.include_router(_financial.router)
mcp_server.finance.include_router(mcp_rules.router)
mcp_server.finance.post("/api/merge-tbank-duplicates")(mcp_tbank.merge_tbank_duplicates)
mcp_server.finance.get("/api/transaction-links/{link}")(transaction_links.inspect_transaction_link)
mcp_server.finance.get("/api/snapshot", response_model=SnapshotResponse)(get_snapshot)
app.add_api_route("/api/mcp", mcp_server.endpoint, methods=["POST"], include_in_schema=False)


@app.api_route("/api/mcp", methods=["GET", "DELETE"], include_in_schema=False)
def mcp_unsupported() -> None:
    """Stateless clients have no event stream or session to close."""
    raise HTTPException(405, headers={"Allow": "POST"})


@app.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
def api_not_found(path: str) -> None:
    """Handle api not found."""
    del path
    raise HTTPException(status_code=404, detail="Not Found")


if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str) -> FileResponse:
        """Handle spa."""
        return _serve_spa(STATIC_DIR, path)
