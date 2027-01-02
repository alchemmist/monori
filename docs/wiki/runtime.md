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

[Example Compose](../../deploy/docker-compose.example.yml) separates [nginx](../../deploy/nginx.conf), back and browser sync. This is not a map of hosted environments. [FastAPI](../../server/app/main.py) can alternatively serve a built SPA when the static directory exists at import. Register routes **before** the unknown `/api` fallback, not behind the SPA. The [React root](../../web/src/Root.tsx) separates public routes, login and demo from [application navigation](../../web/src/App.tsx); the [live demo](../../server/fixtures/README.md#live-demo-accounts) authenticates into a temporary server database. Its successful startup does not validate personal login or the configured personal ledger.

## Mobile workspace

Start with [mobile entry](../../mobile/common/main.jsx) and [Vite resolution](../../mobile/vite.config.js), not a copy of the Web app. Both mobile builds reuse [Web state](../../web/src/store.ts), the [financial kernel](../../mfk/INVARIANTS.md) and the existing API. The mobile build substitutes [navigation](../../mobile/common/Navigation.jsx), [ledger](../../mobile/common/Ledger.jsx), [accounts](../../mobile/common/Accounts.jsx) and the [monthly budget editor](../../mobile/common/budget.js). Browser storage references are replaced with `globalThis.monoriMemory` in this build. That substitution is not permission to put credentials or financial records into persistent WebView storage.

| Build | Bridge and settings | Boundary |
| --- | --- | --- |
| Browser | [API transport](../../web/src/apiTransport.ts) and [Settings](../../web/src/pages/SettingsPage.tsx) | No Tauri command. A browser feature is not automatically exposed on mobile. |
| Android | [Android adapter](../../mobile/android/platform/bridge.js) and [Settings](../../mobile/android/platform/Settings.jsx) | Default mobile Vite mode, Chrome target, Kotlin session and [Android-only updater](#android-boundary). |
| iOS | [Typed adapter](../../mobile/ios/platform/native.ts) and [Settings](../../mobile/ios/platform/Settings.jsx) | Explicit `ios` mode, Safari target, `dist-ios`, [native session](#ios-transport). No APK updater. |

### Follow a mobile write

1. [Quick](../../mobile/common/Quick.jsx) owns the submission lock, confirmation and recovery UI. [Entry validation](../../mobile/common/quickEntry.js) checks decimal text, source, currency, category and edit freshness against the current snapshot. Keep calendar dates and integer minor units intact. Uncategorized rows can appear in the ledger without affecting balances; test categorized data before diagnosing a stale total.
2. On iOS the adapter creates a UUID **before** invoking IPC. The gateway rejects reused write IDs within its session. [Endpoint](../../mobile/ios/native/Endpoint.swift) forwards `Idempotency-Key` only on POST to `/api/transactions` or `/api/transfers`. This is not a replay guarantee for edits, deletes, Android or unkeyed callers.
3. [FinancialCreate](../../server/app/routers/financial_create.py) checks the authenticated owner, key, operation and validated request. [Receipts](../../server/schema/financial_create_receipts.sql) commit with the write. Same key and request returns the original ID, different input conflicts, and a new key denotes a new submission. See [server regressions](../../server/tests/integration/test_financial_create.py).
4. A timeout and a confirmed save followed by a failed refresh require different messages. Refresh the authoritative ledger before further edits; reopening the dialog is not reconciliation. Do not retry Save just because a screen or test timed out. See [Quick regressions](../../mobile/common/Quick.test.jsx) and [mobile verification](symptoms.md#mobile-verification).

## iOS transport

The [Swift package](../../mobile/ios/README.md) is linked through the main-window `ios_call` command. Its session actor keeps the bearer in memory, optionally persists it in the device Keychain behind current-set biometrics and exchanges only an opaque handle with callers. The [transport](../../mobile/ios/native/Transport.swift) disables redirects, cookies, credential storage and caching. An authenticated 401 ends the session. A lost response is not evidence that a write failed.

Follow the [main-window capability](../../mobile/src-tauri/capabilities/ios.json) and [permission](../../mobile/src-tauri/permissions/ios.toml) through [Rust dispatch](../../mobile/src-tauri/src/ios.rs), [MonoriBridge](../../mobile/src-tauri/ios-plugin/Sources/MonoriBridge/MonoriBridge.swift) and [IOSGateway](../../mobile/ios/native/IOSGateway.swift). The Rust command transports a string, not a validated HTTP request. Swift decodes the action, checks the session and operation, and builds requests against the natively approved HTTPS server. Never log the envelope: registration and password login contain transient input.

- **Connect and authenticate:** the native prompt approves the server before loading policy. [BrowserFlow](../../mobile/ios/native/BrowserFlow.swift) restricts hosted OIDC to the configured callback and transaction. A successful password or browser exchange is not a verified workspace until the account read succeeds. There is no client refresh grant; reauthenticate on expiry.
- **Resume or exit:** the plugin hides the WebView while inactive and reloads on background. A fresh document gets a new gateway. [BiometricVault](../../mobile/ios/native/BiometricVault.swift) gates optional restoration with the enrolled biometric set and a device-local Keychain item. A cancelled prompt is not a successful unlock. Logout invalidates local enrollment before remote subscription cleanup. [Demo](#ios-simulator-review) instead seals the current document; exiting requires a fresh document, not toggling a flag.
- **Push consent:** [PushService](../../mobile/ios/native/PushService.swift) reconciles owner and server on login. A failed offline opt-out can leave a pending revocation for the same owner. Do not reuse consent on another account. [NotificationDelegate](../../mobile/ios/native/NotificationDelegate.swift) does not follow payload URLs. Permission, token issuance, [server registration](../../server/app/routers/push_devices.py) and provider delivery are distinct checks.

[APNs delivery](../configuration.md#apns-delivery) is separate from snapshot invalidation and MCP. The [announcement](../../server/app/routers/announcements.py) and [recurring](../../server/app/routers/recurring.py) writers stage owner-scoped work in their transaction. A [lifespan worker](../../server/app/push.py) atomically reserves an attempt, then sends with HTTPX's HTTP/2 transport outside the database lock. The alert is only a hint to refresh authenticated state.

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

[Transfer actions](../../web/src/store/transfers.ts) ignore late link and delete responses from a replaced session. If a [reload](../../web/src/store/loading.ts) is still waiting to publish when a write succeeds, discard that read so it cannot undo the link or restore deleted legs. If the reload already replaced the snapshot while the write was pending, read again after success: the replacement may already include the write. A successful link also triggers a read if both local rows now point to the same account. Do not reject the committed link or subtract deleted legs twice. Without a replacement, subtract the server's `deleted` count even when neither leg is loaded. See the [deferred request tests](../../web/src/store.transfer-reconciliation.test.ts).

`main.py` attaches `live.identify` to a specific router list. Middleware publishes successful mutating methods for that principal, not every SQL change. [Long polling](../../server/app/live.py) wakes waiting tabs; [browser handling](../../web/src/live.ts) uses the cursor and tab identity to avoid echoes. This is single-worker invalidation, not a durable event log. See [API limits and exceptions](../api.md#snapshot).

[MCP](../../server/app/mcp_server.py) authenticates [personal tokens](../../server/app/routers/mcp_access.py) independently of the JWT allowlist. It has its own principal context, internal FastAPI router set, cached OpenAPI-derived tool catalog and publish path. Adding a route to an included router may change tools even without editing MCP code. Conversely, recurring payments are not mounted on that internal app. [MCP SQL](../../server/app/mcp_sql.py) projects owner data into an isolated process; distinguish this from [browser SQL](../../web/src/transactionSql.worker.ts) and the [admin console](../../server/app/routers/admin_sql.py).

## Import and sync

Statement preview is not a reservation. [Import routes](../../server/app/routers/imports.py) and [ingestion](../../server/app/ingest.py) must preserve [occurrence counts](../importing.md#deduplication), original import identities and manual overrides. Evaluate [rules](../rules.md) on routed account facts. Manual bank delivery has additional [matching logic](../../server/app/delivery_matches.py); don't apply the paste algorithm twice.

For bank sync start at [connections](../../server/app/routers/connections.py). [FNS](../../server/app/routers/connection_fns.py) branches before bank account selection: it stages receipts and matches rather than importing a bank statement. Its [schedule](../../server/app/routers/connection_schedule.py) uses a cached login, not a per-account baseline. For bank statements distinguish [legacy delivery](../../server/app/routers/connection_delivery.py) from a period request:

1. [Validate capabilities](../../server/app/routers/manual_sync.py) and [claim](../../server/app/routers/sync_claims.py) the selected bindings. A connection is a login, not necessarily one account. Changing mappings can invalidate a pending challenge.
2. [Execution](../../server/app/routers/sync_execution.py) uses a local runner or [remote client](../../server/app/remote_runner.py) to the private [worker](../../server/app/sync_service.py). Challenges park live state; a durable receipt cannot recreate a browser. Background dispatch opens its own database connection and releases its slot in `finally`.
3. `_commit_window` calls [receipt application](../../server/app/routers/sync_receipts.py) before acknowledging a stream window. Rows, coverage, progress and replay evidence must agree before the next delivery. Imported rows alone do not prove complete coverage. Use [recovery by status](../sync-history.md), not a blanket rerun.

[Scheduled refresh](../../server/app/sync_schedule.py) is a separately gated API lifespan thread. [Recurring payments](../api.md#recurring-payments) instead advance on explicit processing; they do not depend on a bank session.

## iOS Simulator review

The [iOS review target](../../mobile/ios/Simulator.md) serves the same demo and MFK through `tauri://localhost`. Choosing Demo seals the current document against native requests. Real accounts require a separate document and native server approval or biometric unlock. The Android HTTPS origin remains specific to Android.

## Android boundary

Android shows the monthly budget only (year selection remains), repeats amount labels per category and honors seasonal decoration settings. Marked Android OIDC callbacks attempt a package-specific return once and keep a manual button; unmarked browser transactions still finish on the web.

The [Tauri client](../../mobile/README.md) embeds the Vite workspace and MFK WASM. Only the local HTTPS main frame may call the Kotlin bridge. Session handles stay distinct from native bearer credentials. Mobile demo startup uses the bundled fixture in memory, unlike the server-backed browser demo. The [distribution contract](../../mobile/android/RELEASE.md) is independent of account authentication.
