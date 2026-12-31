# Runtime boundaries and data flow

Monori stores per-user financial facts, not a shared spreadsheet or a browser-owned budget. Categories describe purpose; accounts locate movements. [Envelope math](../budgeting.md#how-the-math-works) spans on-budget accounts. [Tracking](../accounts.md#tracking-accounts) is independent of account type. A transfer across that boundary affects available cash without becoming earned income.

```mermaid
flowchart LR
    SPA[React / Zustand] -->|HTTP via front or dev proxy| API[FastAPI]
    SPA -->|local calculations| WASM[MFK WASM]
    Agent[MCP client] -->|personal token| API
    API -->|native projections| Native[MFK Python binding]
    API --> DB[(SQLite or PostgreSQL)]
    API -->|optional private HTTP| Worker[Sync service]
```

[Example Compose](../../deploy/docker-compose.example.yml) separates [nginx](../../deploy/nginx.conf), back and browser sync. This is not a map of hosted environments. [FastAPI](../../server/app/main.py) can alternatively serve a built SPA when the static directory exists at import. Register routes **before** the unknown `/api` fallback, not behind the SPA. The [React root](../../web/src/Root.tsx) separates public routes, login and demo from [application navigation](../../web/src/App.tsx); a working demo does not validate API authentication or persistence.

Android offers only the monthly budget, with calendar year selection but no annual grid or annual column preference. It reuses the shared budget editor and calculations. [Mobile budget styles](../../android/mobile/budget.css) group totals and repeat the three amount labels per category; keep their order aligned with the shared month grid.

Android **Settings → Appearance → New Year decorations** uses the shared web preference and device-local season (December 20 through January 10). Mobile styles reduce snow density on narrow screens and keep frost above the dock. Reduced motion retains static frost only.

Android **Settings → Application** uses a [separate native update client](../../android/mobile/README.md#android-update-consumer-pending-release-integration) for signed public GitHub releases. Checks require a build-time public key; the demo only simulates the flow.

The [Tauri Android preview](../../android/mobile/README.md) packages the web store and Rust WASM assets locally. On Android, **Open demo** enters `/demo/dashboard` using the [shared web fixture loader](../../web/src/demo/demoData.ts) without a server. The bridge blocks API and native authentication calls until **Exit demo** reloads the document. The shared Dashboard opens first. The [glass navigation](../../android/mobile/Navigation.jsx) opens a right-side menu and the [mobile ledger](../../android/mobile/Ledger.jsx) stays in list mode. Mobile page substitutions live in [Vite configuration](../../android/mobile/vite.config.js); a local-origin [message bridge](../../android/mobile/bridge.js) sends API requests through [Android transport](../../android/mobile/src-tauri/gen/android/app/src/main/java/io/monori/app/MobileSession.kt). The preview is not a remote web deployment and does not change server CORS. For SSO, Android App Links can return directly. If the browser loads the [web callback](../../web/src/components/SsoButton.tsx), the [Android return helper](../../web/src/components/androidReturn.ts) routes marked state to a fixed preview or release package, with one automatic attempt and a manual button. Deploy that web change alongside the APK. The browser marker does not authenticate a user: native matches the pending marked state and sends the original server state and transaction to finish.

The [Compose development client](../../android/README.md) uses the authenticated full JSON snapshot, not the browser’s compact bootstrap. Its [JNI adapter](../../android/native/src/lib.rs) batches local projections through the same Rust crate. Persisted mutations still go through FastAPI. SDK and NDK setup are isolated from the web and server builds.

## Identity and storage

- [Registration](../../server/app/routers/auth_router.py) creates a user and Cash account. [OIDC](../../server/app/routers/oidc.py) linking is distinct from email matching. [Authentication](../../server/app/auth.py) identifies the caller; queries must still scope every referenced ID. Check group ownership for categories and account ownership for transactions. Admin capabilities are separate; see [configuration](../configuration.md#api-authentication).
- [Database selection](../../server/app/db.py) checks `MONORI_DATABASE_URL` only when `connect` receives no explicit path. An explicit SQLite test file can therefore pass while PostgreSQL is broken. SQLite bootstrap runs once per resolved path per process under a lock. Existing versioned databases upgrade; fresh ones execute [assembled SQL](../../server/app/sqlite_schema.py) and stamp head. The WAL pragma in [base SQL](../../server/schema.sql) is not the final journal setting: bootstrap applies the [configured mode](../configuration.md#environment-variables) afterward. Legacy adoption is conditional, not permission to stamp arbitrary databases.
- [PostgreSQL](../../server/app/pg_runtime.py) adapts SQLite-style calls, including insert IDs and selected SQL constructs; it is not a general dialect translator. The lifespan pool is scoped by middleware to [startup reads](../../server/app/load_trace.py), not all requests. SQL upgrades and grants are [separate](../postgres-migration.md).

## Which movements count?

For reconciliation [finance.balances](../../server/app/finance.py) passes even hidden rows and split presence to [native balance logic](../../kernel/src/monori/utility.rs). See [accepted movements](../accounts.md#balances). In contrast [snapshot serialization](../../server/app/deps.py) filters hidden transactions and [transfer projection](../../server/app/transfer_service.py) omits pairs with hidden legs. Do not reconcile using a sum over snapshot rows.

[Matching](../../server/app/transfer_match.py) ranks candidates by days, mismatch, hint and IDs. [Linking](../../server/app/transfer_service.py) rechecks eligibility under lock, saves the two old categories, then clears active categories. Splitting can restore saved categories; deleting a category may have cleared its saved reference. See [boundary examples](../accounts.md#tracking-accounts) and [transfer tests](../../server/tests/integration/test_transfers.py).

## Two read paths

Follow [load](../../web/src/store/loading.ts) → [API selection](../../web/src/api.ts) → [frame decoding](../../web/src/ledgerTransport.ts). Route, requested floor and required detail matter more than the name `Snapshot`.

1. **Budget entry.** `/api/budgets/view` returns a consistent catalog and portable basis, normally with a native initial table for the requested year. A checked MBV2 table can paint read-only before WASM; MBV1 waits for the kernel. A busy native slot is not a bad packet. A 404 or 422 permits ledger fallback, not a general retry on arbitrary errors. See [basis, cache keys and limits](../../mfk/README.md#portable-budget-basis) and [budget router](../../server/app/routers/budgets.py). Never merge a basis with separately fetched assignments as though they shared a read transaction.
2. **Ledger entry.** A light snapshot can seed recent rows. With binary negotiation `get_snapshot` writes `MFKS`, a little-endian 32-bit metadata length, JSON without transactions and a native ledger page. [Paging](../../web/src/store/paging.ts) fills older windows; the compact projection is not an empty ledger. A newer load or session change can supersede an in-flight response. Preserve generation and ownership checks across awaits.
3. **Calculation.** [Engine adapters](../../web/src/engine/) translate into the same [Rust library](../../kernel/src/) used by the native binding. [Snapshot construction](../../kernel/src/monori/snapshot.rs) checks completeness and account currencies. [Journal](../../kernel/src/journal.rs) and [queries](../../kernel/src/query/) own posting and reporting semantics. Preserve exact units and checked conversions across [binding boundaries](../../mfk/INVARIANTS.md). A failed projection is not a zero balance.

### Three different freshness signals

| Signal | Scope and invalidation |
| --- | --- |
| `X-Monori-Cursor` | Per-user, in-memory notification cursor captured before a read. Not a database version. |
| `X-Monori-Ledger` | [Pinned read](../../server/app/deps.py) of `users.ledger_revision` (SQLite transaction or PostgreSQL repeatable-read). Check revision triggers on **both** engines when changing page inputs. Never concatenate mismatched revisions. |
| `ETag` | Representation of a specific page. [Page service](../../server/app/routers/transaction_pages.py) can return 304, a smaller delta against a retained user-specific base, or full bytes. Only limit/offset-only binary windows qualify for its revision shortcut. |

[Browser storage](../../web/src/ledgerCache.ts) uses encrypted Cache Storage by default, with opt-in SQLite (`monori_ledger_storage`). A matching verified revision can satisfy SQLite reads; otherwise validate cached bytes. Eviction or an unavailable cache must not change financial results. This cache is separate from [in-memory report retention](../perf/report-retention.md).

## Writes and invalidation

[Store actions](../../web/src/store/) issue requests through [transport](../../web/src/apiTransport.ts). For correlated reads and writes, `begin_write` takes SQLite `BEGIN IMMEDIATE` outside a transaction or a PostgreSQL transaction advisory lock. Acquire before checking mutable preconditions. Commit before reporting success.

`main.py` attaches `live.identify` to a specific router list. Middleware publishes successful mutating methods for that principal, not every SQL change. [Long polling](../../server/app/live.py) wakes waiting tabs; [browser handling](../../web/src/live.ts) uses the cursor and tab identity to avoid echoes. This is single-worker invalidation, not a durable event log. See [API limits and exceptions](../api.md#snapshot).

[MCP](../../server/app/mcp_server.py) authenticates [personal tokens](../../server/app/routers/mcp_access.py) independently of the JWT allowlist. It has its own principal context, internal FastAPI router set, cached OpenAPI-derived tool catalog and publish path. Adding a route to an included router may change tools even without editing MCP code. Conversely, recurring payments are not mounted on that internal app. [MCP SQL](../../server/app/mcp_sql.py) projects owner data into an isolated process; distinguish this from [browser SQL](../../web/src/transactionSql.worker.ts) and the [admin console](../../server/app/routers/admin_sql.py).

## Import and sync

Statement preview is not a reservation. [Import routes](../../server/app/routers/imports.py) and [ingestion](../../server/app/ingest.py) must preserve [occurrence counts](../importing.md#deduplication), original import identities and manual overrides. Evaluate [rules](../rules.md) on routed account facts. Manual bank delivery has additional [matching logic](../../server/app/delivery_matches.py); don't apply the paste algorithm twice.

For bank sync start at [connections](../../server/app/routers/connections.py). [FNS](../../server/app/routers/connection_fns.py) branches before bank account selection: it stages receipts and matches rather than importing a bank statement. Its [schedule](../../server/app/routers/connection_schedule.py) uses a cached login, not a per-account baseline. For bank statements distinguish [legacy delivery](../../server/app/routers/connection_delivery.py) from a period request:

1. [Validate capabilities](../../server/app/routers/manual_sync.py) and [claim](../../server/app/routers/sync_claims.py) the selected bindings. A connection is a login, not necessarily one account. Changing mappings can invalidate a pending challenge.
2. [Execution](../../server/app/routers/sync_execution.py) uses a local runner or [remote client](../../server/app/remote_runner.py) to the private [worker](../../server/app/sync_service.py). Challenges park live state; a durable receipt cannot recreate a browser. Background dispatch opens its own database connection and releases its slot in `finally`.
3. `_commit_window` calls [receipt application](../../server/app/routers/sync_receipts.py) before acknowledging a stream window. Rows, coverage, progress and replay evidence must agree before the next delivery. Imported rows alone do not prove complete coverage. Use [recovery by status](../sync-history.md), not a blanket rerun.

[Scheduled refresh](../../server/app/sync_schedule.py) is a separately gated API lifespan thread. [Recurring payments](../api.md#recurring-payments) instead advance on explicit processing; they do not depend on a bank session.
