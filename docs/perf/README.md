# Performance testing

The performance suite exercises the production nginx, FastAPI, SQLite, and built frontend images in the isolated compose stack. It never calls the T-Bank connector.

## Run it

Install the project dependencies and Playwright Chromium once:

```console
make install
cd tools/frontend-perf && npx playwright install chromium
```

Run the complete baseline or one layer:

```console
make load
make load-api
make load-api-read
make load-api-write
make load-api-import
make load-e2e
make load-fe
make load-sqlite
```

Docker Compose is used by default. Podman users can pass `COMPOSE="podman compose --in-pod=false"`. `LOAD_LEVELS="10 25 50 75 100"` changes the concurrency ladder and `LOAD_DURATION=1m` changes the time spent at each level. Raw k6 summaries, logs, Lighthouse reports, navigation timings, and container resource samples are written to `reports/perf`.

The `Performance suite` GitHub workflow exposes the concurrency levels and duration as manual inputs and uploads every report as an artifact. Pull requests run a shorter SLA chain after coverage: a one-VU k6 pass, then the frontend absolute-budget pass. The frontend job caches its raw Lighthouse and Playwright measurements for the regression job, which only measures the target branch before comparing both revisions. Bundle-size measurement runs in parallel with the frontend SLA pass.

## Workloads and SLOs

`auth` measures password verification and token creation. `read` measures the light snapshot used by Budget, Year grid, and Dashboard plus paginated transaction reads. `write` changes a budget, creates a transaction, and categorizes it. `import` parses and commits a deterministic 25-row statement. `e2e` runs the full API journey through nginx: Budget read, budget assignment, statement preview and commit, then Dashboard read.

Read p95 must stay below 300 ms, write p95 below 800 ms, import p95 below 3 seconds, and operation errors below 0.5%. A concurrency level passes only when every coded k6 threshold passes. The saturation point is the highest passing level before the first failure. The frontend target is LCP below 2.5 seconds, TBT below 300 ms, and CLS below 0.1. Existing TBT debt has explicit route budgets of 2 seconds for Dashboard and 800 ms for Transactions; the regression gate prevents those exceptions from hiding further degradation. TTI, main-thread time, and interaction timings are explicitly report-only and excluded from the verdict.

Dashboard and Year grid have no dedicated backend aggregate endpoint; both derive their views from `/api/snapshot`, so the read scenario measures that source path. Monori stores account currency labels but has no exchange-rate API, so there is no currency-rate endpoint to load-test yet.

## Read the reports

`summary.md` contains RPS, latency percentiles, error rate, integrated CPU-seconds, and peak combined RAM for the backend and frontend containers. Compare results only on the same host class and architecture. CPU-seconds are integrated from one-second container-stat samples, so very short smoke runs are directional rather than precise.

`frontend.md` reports the median of three Lighthouse or Playwright runs per route and metric. Bundle weight stays in the separate bundle-size gate and is not duplicated here.

The deterministic seed contains 500 transactions, two category groups, two categories, and twelve budget cells. Import descriptions include the virtual user and iteration so load-generated rows remain unique while the initial dataset stays identical.

## Change an SLO

Backend thresholds live in `performance/k6/api.js` and `performance/k6/journey.js`. Frontend budgets and route coverage live in `tools/frontend-perf/config.json`; the absolute interaction target lives in `tools/frontend-perf/baseline.mjs`. Update the coded threshold and this document together, then replace `baseline.md` with a complete run from the same reference host.

## Signed-in page-load diagnostics

For an initial Budget navigation, `GET /api/auth/me` starts a fresh `monori-api`
trace. The browser forwards its `X-Monori-Parent` value as W3C `traceparent` only
on the budget view, snapshot, transaction reads and the timing report during
the first two minutes. `X-Monori-Trace` identifies the trace in DevTools.
In Grafana, search Loki with `{k8s_namespace_name="monori"} |= "monori_load "`
and filter by `trace_id`. Look up that ID in Tempo when the dedicated OTLP/HTTP
exporter is configured and the sampler retained the trace. Without an endpoint
only the correlated application logs and response headers are available.

The authenticated `POST /api/performance/budget` sends only four integer query
parameters in milliseconds (0–120000) after two animation frames following the
first budget mount. `paint` is elapsed navigation time, not a measured screen
presentation timestamp. `wasm` measures initialization, `grid` the first basis
and table call, `fetch` the budget request through frame decoding. Timings are
untrusted and can overlap. The report returns 204, does not publish financial
changes and is never retried. Server times end at response headers, not the last
byte. Compare `cache`, `read_ms`, `project_ms` and per-route `server_ms`; inspect
the transaction count query, hydration, usage recording and native MFK spans
before attributing delays to a specific layer. Never attach credentials, ledger
contents, SQL text, descriptions or raw exceptions to telemetry.

For PostgreSQL, the API lifespan opens a pool of 2–8 physical connections per
process for the traced GET routes, including their authentication and usage
accounting. A request leases each connection separately; close rolls back any
unfinished transaction before returning it. SQLite, other routes, the console,
standalone jobs and sync workers do not use this pool. A burst reuses a recent
socket check for up to five seconds while still checking for peer disconnects.
No financial statement is automatically replayed on connection loss.

Compare `db.pool.acquire` (queue and connection validation), `db.connect`
(direct connection), `db.sql`, `db.write_lock`, `db.commit` and `db.pool.release`.
SQL spans contain no query text or parameters. One page uses one bound JSON ID
list for all splits, regardless of page size, and reuses it for refund lookup.
Run `bash scripts/pgtests/run.sh -k test_load_trace` against a disposable cluster
to verify session reuse, rollback and trace propagation.

## SQLite OPFS experiment

In a disposable Chromium profile with synthetic data, set
`localStorage.setItem('monori_ledger_storage', 'sqlite')` on the login page
before signing in. Remove the setting and reload to return to Cache Storage.
Run `web/e2e/sqlite-opfs.spec.ts` against the built application to check a cold
page, a validated reload and logout cleanup. This setting contains no ledger data.

The opt-in worker opens SQLite's synchronous access handle pool in a private
OPFS directory under an origin-wide Web Lock. Each operation closes SQLite and
pauses the pool before releasing the lock. Rust identifies records by transaction ID
and fingerprints the exact MFKL bytes. The worker receives a non-extractable,
session- and address-bound key, not a token. An authenticated encrypted
directory maps ordered IDs and SHA-256 fingerprints to SQLite slots. Each
record is independently sealed with AES-GCM using its directory entry as
associated data. Reordering an unchanged record only changes the directory.
A changed record replaces its slot; removed slots are deleted in the same
transaction. The header has a reserved identity. Moving between request
addresses requires re-encryption. Addresses, slots, lengths, counts and write
patterns remain observable. IDs, fingerprints, dates, amounts and descriptions
are not stored in clear. Old page caches are disposable.

A failed storage read becomes a network read. Logout requests removal of the
directory, not secure erasure of the underlying disk. This does not provide
offline authorization.

On an unfiltered Transactions reload, the authenticated MFKS seed supplies
100 recent rows and a database revision. Only a matching revision can open
the encrypted default projection. It contains Rust's summary, facets and
packed row keys plus physical positions, not a financial session. Scrolling
beyond the seed requests only missing IDs in the virtual window. SQLite reads
their indexed slots and the worker checks the page revision and authenticates
the records before returning the requested bytes. The table keeps its existing
spacers while the next window is pending. Budget entry prefetches just the seed
in this mode. Cache Storage behavior is unchanged.

The index is still linear in row count. The first non-default query, selection,
edit, report or unavailable window resumes a complete ledger fill. A matching
page revision skips the HTTP page request; other revisions use server validation
and MFKD or full replacement. This is not a server-side change log. In
particular a changed revision can still require checking every older page.
Compare time to first row, final counter and first uncached query separately:
the final counter on a warm default view no longer means all records are in RAM.

See the [CI and release timing study](ci-release.md) for Actions measurements.
