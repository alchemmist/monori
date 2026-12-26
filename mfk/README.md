# Monori Finance Kernel (MFK)

The entire production library is in [kernel/src](../kernel/src/). `model.rs` validates facts and links, `journal.rs` builds postings, `query.rs` projects reports, `api.rs` handles transitions, `monori.rs` imports application data, `dashboard.rs` and `workbook.rs` format financial projections, and `lib.rs` exposes the wire entry point and the original refund interface.

The [test suite](tests/) owns all fixtures, property tests, proofs and cross-runtime checks. The [Python](bindings/python/) and [WASM](bindings/wasm/) bindings and the [CLI](cli/) are separate workspace members. Build only the library with `cargo build --locked -p mfk`; run its Rust tests with `cargo test --locked -p mfk-tests`.

## Portable budget basis

`GET /api/budgets/basis?floor=2026-01` authenticates the user, reads a consistent snapshot and returns `application/vnd.monori.mfk` with private, no-store caching. The native Python binding receives the internal snapshot as UTF-8 JSON bytes and returns bytes directly. No transaction rows, descriptions, account details or connection credentials cross the wire in this response. The packet still contains sensitive financial data.

MFKB v2 uses the six-byte prefix `MFKB 02 03` (ASCII magic, binary protocol version, snapshot rules generation), then a canonical Postcard payload. Field order, enum variants and their types in `Packet` and nested types are part of the protocol. Change the version for incompatible changes. The payload includes the opening floor, currency, groups, categories, assignments and ordered monthly facts, using net spending for both reporting and carry. Deploy native and WASM builds together; earlier packets must be regenerated. The decoder rejects unknown versions, noncanonical data, invalid monetary ranges and packets larger than 16 MiB. This is a checked decode, not a native memory dump or zero-copy archive.

```ts
const basis = new BudgetBasis(await api.budgetBasis("2026-01"));
try {
    const original = basis.table("2026-12", []);
    const preview = basis.table("2026-12", [42n, 2026n, 1n, 200000n]);
} finally {
    basis.free();
}
```

Each preview applies ordered `[category ID, year, month, minor units]` overrides to the original assignments without mutating them. The last override wins. The result uses the grid layout below. A request may visit at most one million period/category slots including the monthly totals and sparse historical replay. This read-only API cannot authorize writes. Do not mix it with separately fetched application state.

The signed-in browser opens `/budget` with `GET /api/budgets/view?floor=2020&year=2026`, using its local current year. The normal response starts with ASCII `MBV2` and three little-endian unsigned 32-bit byte lengths: metadata, table and packet. Those sections follow in that order. UTF-8 JSON metadata contains editor labels, assignments, year bounds, effective category counts, the real transaction total and the requested `year`, without transaction rows or transfer pairs. The table uses the grid layout below with signed little-endian 64-bit words. Its months cover January of `max(start, year - 1)` through December of `year`; the preceding year preserves January's carry-in explanation. The native Python binding derives this table from the exact MFKB packet in the frame. One database read transaction supplies all inputs. Omitting `year` retains the legacy `MBV1` framing: magic, metadata byte length, JSON metadata and packet. New clients also accept MBV1 and wait for WASM before displaying it. Each API worker admits at most one native initial-table calculation at a time. If that slot is busy, a cache miss returns MBV1 with the same basis instead of queuing more native work; this temporary fallback is not cached for the year-selected request. Cached MBV2 responses do not need the slot.

A checked MBV2 table can paint while WASM is still loading. This initial grid is read-only and shows unarchived categories without goal progress; editing, goals, other periods and other consumers wait for kernel readiness. The ready budget reuses the initial table until assignments change or another year is selected. Recalculating an edited bootstrap stays within its initial year; selecting a missing year computes only through that selection, not through an unrelated future year recorded in the ledger. An unsupported selection shows a local error and keeps the year picker available. Initialization failure reports a load error; retrying the load can initialize the kernel again. The server captures the live change cursor before starting the read. External writes refresh the whole frame; local edits pass only overrides to the immutable WASM basis. The same projection supports Categories, Settings and Admin navigation independently of transaction paging. Only after a successful current compact response is installed and the kernel is ready does the browser start a private light ledger read and older pages. Failed, superseded and fallback loads do not start speculative reads. Ledger routes can take over those requests when the session, snapshot identity, cursor and total still match.

Each server process retains at most 32 complete frames of up to 1 MiB each. A hit requires the authenticated user, requested floor, optional initial year and a SHA-256 digest of all metadata, splits and visible movement inputs from the current database snapshot. This still reads the ledger on each request but skips Python row expansion and native compilation on hits, including after a browser hard reload. Out-of-process changes are visible without relying on process-local notifications. A different row order can cause a harmless miss. The live cursor is always fresh, never cached. `Server-Timing` separates database reads, projection work (including input matching) and cache status.

Changing the opening floor, reporting currency, valuations or category inputs invalidates the basis. Dashboard, Accounts, Transactions, restored detail tabs and the demo use the ledger path. The browser can also use the existing ledger path against an older API (404) or when a basis cannot be compiled (422). A missing history is never a complete ledger for other financial calculations.

Run `make mfk-parity` to verify a native packet in Chromium and `node mfk/tests/grid.mjs --basis --million` for a deterministic eight-year workload. The latter compares every returned table word with the full WASM calculation. Timings separate native compilation from WASM decoding and rendering (table construction only). Native time includes decoding the internal JSON but excludes database access, Python snapshot creation, HTTP and compression. Gzip sizes are simulated. The memory high-water mark includes the full reference session.

## Browser budget grid

The `budget_grid` action takes a `context` and a complete replacement `budgets` array in Monori snapshot format. It returns `budget` without analytics, ledger or detailed category diagnostics. It does not modify the session. The browser reuses a session only while the opening floor, transaction count and immutable account, group, category, transfer and transaction collections match. Editing assignments reuses the ledger summary for the same context. `GRID-001` checks replacement, carry and goals.

The browser calls `Session.budget_table` with the same `budget_grid` request. It uses the same Rust calculation and overflow checks as JSON, but returns only visible grid fields as an owned `BigInt64Array`. The first three words are format version 1, category count and group count, followed by the category IDs and group IDs in row order. For each successive month:

- Each category contributes assigned, outflow, balance and spent.
- Each group contributes assigned, outflow and positive balance.
- The final six words are inflow, reserved refunds (zero), available, assigned, cash deficit and overspent.

This layout requires numeric Monori IDs. The browser checks the version, dimensions and safe integer range before rendering. General-purpose JSON clients keep the existing response, including goal details. An invalid edit returns a diagnostic, never a partial table.

After `make mfk-web`, run `node mfk/tests/grid.mjs` to compare every packed field to JSON and measure load, first projection and median warm edits (31 calls, milliseconds). Add `--million` for a memory-intensive million-transaction run. Warm timings include request serialization and the WASM call but not conversion to React models or rendering. Linear memory is a high-water mark, not total browser memory.

`make mfk-web` uses the size-optimized Cargo `wasm` profile with overflow checks. Vite resolves the HTML preload and binding to the same fingerprinted URL. The production image serves precompressed gzip when accepted and retains the original WASM for other clients.

## Development

Version 0.2 implements a standalone snapshot kernel. See the [contract, commands, decisions and invariants](INVARIANTS.md) and [executable snapshot examples](tests/scenarios/snapshots.json). Application migration is in progress: browser projections use WASM, while reconciliation, refund validation and workbook reporting use the native Python binding. No project services or database are needed for the Rust workspace.

The original compatibility input is one categorized purchase and its linked credits. Supply all amounts in minor units as canonical decimal strings. Canonical means the exact `i64` decimal representation: `-5000000` and `100` are valid; `+100`, `0100` and `-0` are not. Purchases must be negative and credits positive. Net expense and remaining refundable amount both equal gross less all linked credits, regardless of posting order. The enclosing purchase identifies the target. Ledger entries reference facts by ID; look up the movement date and account on that fact. Envelope outflow is a positive magnitude in the purchase period. Net expense belongs to the economic date. The server also uses this interface to validate the complete persisted set of credits on each refund target.

Use Rust 1.100.0 with rustfmt and Clippy, Python 3.15, uv and Node 22:

```sh
rustup target add wasm32-unknown-unknown
cargo install --locked wasm-bindgen-cli --version 0.2.130
(cd web && npm install && npx playwright install chromium)
make mfk-parity # includes headless Chromium
make mfk-proofs # requires z3
make mfk-compare
jq '.[0].facts' mfk/tests/scenarios/snapshots.json | target/release/mfk-cli calculate
target/release/mfk-cli replay mfk/tests/scenarios/refunds.json REFUND-002
jq '.[0].facts' mfk/tests/scenarios/refunds.json | target/release/mfk-cli calculate
```

Override `MFK_PYTHON` to select the same interpreter for wheel building and installation. Add a named case with a unique ID, facts and an independently calculated expected result to [the catalog](tests/scenarios/refunds.json). The CLI compares JSON values. Node loads the web bindings and compares the CLI, WASM and the installed wheel independently to the same expectations. Snapshot cases use independently specified expectations for selected paths, then compare the entire response across runtimes and input permutations. `tests/browser.mjs` independently loads the generated web module in Chromium using intercepted assets. These tests do not exercise deployment.

## Local performance sample

`make mfk-compare` compares the Rust projection with frozen TypeScript results captured at `891e021e` in `tests/scenarios/legacy.json`. The comparison moves each synthetic refund back one month to its food purchase before checking cash outflow, cash balance, cash deficit and availability. Snapshot scenarios check restated consumption separately. Synthetic mixed data includes linked refunds, transfers, income, splits, goals and unclassified evidence. One local macOS arm64 run, Node 24, release WASM, milliseconds. WASM 930,937 bytes; initialization from bytes about 11 ms. Linear memory is the allocated high-water mark including a second full rebuild, not live object size. Results are not a production latency guarantee.

| Movements | Legacy selected views | Serialize state | WASM session load | First projection | Compact assignment preview | Full JSON rebuild | Linear MiB |
| --------: | --------------------: | --------------: | ----------------: | ---------------: | -------------------------: | ----------------: | ---------: |
|     1,000 |                  10.7 |             0.3 |               6.3 |                8 |                        1.9 |               3.9 |       2.25 |
|    10,000 |                  23.4 |             2.7 |              16.1 |              3.3 |                        0.6 |              21.6 |       15.5 |
|   100,000 |                   198 |            26.4 |             183.7 |             22.7 |                        0.5 |             303.3 |        117 |

Legacy measures selected reports, not the new wire protocol. Preview is warm, reuses the summary, and returns all replacement assignments plus effects and diff. Rebuild serializes the whole new request, compiles, projects and parses the response. The benchmark asserts equal effects; cold load is not free.

## Replay order and identity

For valid calendar dates (`YYYY-MM-DD`), credits are processed by date, then lexicographic ID. This makes the first failing credit reproducible: in `REFUND-012`, credit `a` precedes `r` even when supplied last. Their sum exceeds the purchase, so `r` fails in both permutations. The purchase reserves its ledger ID before any credits. `duplicate_fact` names the shared ID, never a row position. All ledger IDs are checked before credit validation or allocation. A collision stops projection without returning either output map (`REFUND-013`, `REFUND-014`), even if a duplicate also exceeds the purchase cap (`REFUND-018`).

## Migration inventory (in progress)

| Surface                | Migrated                                                                                                                             | Still to check                                                               |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------- |
| Budget and goals       | Browser WASM projects balances, carry, debt and goal progress. Goal scheduling uses a compact command preview.                       | Validate bulk/copy operations against authoritative persisted state.         |
| Analytics              | MFK supplies monthly and annual series, merchants, profiles, discipline, dashboard buckets and ratios.                               | Profile real workloads and verify complete snapshot handling on every route. |
| Refunds and splits     | Shared eligibility and amount checks, per-part persisted caps, immutable part UID on reorder and explicit refund target.             | Audit hidden originals, stale edits, import, backfill and sync paths.        |
| Account reconciliation | WASM and native bindings calculate accepted balances and deltas.                                                                     | Review hidden adjustments, incomplete history and transfer presentation.     |
| Workbook               | MFK supplies envelope and economic views. The grid retains the historical calendar-year running balance; this is not envelope carry. | Review the mixed-currency export policy and legacy invalid inputs.           |
| Budget writes          | Single and bulk edits can send `expectedAmount` for a compare-and-set under the database write lock. Existing clients can omit it.   | Extend stale-write protection to dependent reads and copies.                 |

### Application boundary

The compatibility adapter accepts the current snapshot DTO (integer IDs and safe integer minor units), distinct from the versioned kernel protocol (canonical decimal strings). It normalizes persisted part UIDs before projection. Internal UI IDs for unsaved parts never become persisted refund targets. Session construction errors stop projection; there is no fallback calculator. Partial history must not be used for final budget figures.

The Monori adapter consumes stored valuations; it does not fetch or calculate exchange rates. `amount` and split amounts are transaction-currency minor units. Supply `accountAmount` and `openingBalance` for account balances and reconciliation, and `baseAmount` and `openingBaseAmount` for reports, budgets and workbook summaries in `baseCurrency`. Legacy inputs without valuations fall back to the original amounts. The workbook Transactions sheet retains the original amounts and currencies. See [adapter invariants](INVARIANTS.md#monori-currency-valuations) for rounding, refunds and transfers.

The dashboard retains the existing calendar-year and last-12-closed-active-month windows; its explicit local date supplies the forecast denominator.

- [x] Run legacy engine tests and characterize a cross-period pair.
- [x] Exercise linked purchases through CLI, web bindings in Node and native Python.
- [ ] Complete consumer inventory including imports, sync, MCP, persistence and UI.
- [ ] Review types, invalid states, transit and proof obligations.
- [ ] Migrate projections, commands, explanations, adapters and storage.
- [ ] Verify development, production packaging, performance, CI and release gates.

## Review experiment: confirmed transfers

`web/src/engine/transferPeriods.test.ts` measures bank balances and budget. `tests/transit.rs` models the alternative for confirmed, equal legs only. Start with RUB 100,000 on card and zero cash. Both approaches retain RUB 100,000 available and no income or spending.

| Cutoff |   Card |  Cash | Bank sum | Proposed transit | Including transit |
| ------ | -----: | ----: | -------: | ---------------: | ----------------: |
| Jan 30 | 100000 |     0 |   100000 |                0 |            100000 |
| Jan 31 |  50000 |     0 |    50000 |            50000 |            100000 |
| Feb 1  |  50000 | 50000 |   100000 |                0 |            100000 |

Only use both legs known at calculation time. Neither model warrants guessing a missing leg. The experiment is not a production policy or a proof.

### Statement and sync amount boundary

The T-Bank DOM feed and Yandex Pay connector extract localized amount tokens. `bank_amount` normalizes whitespace, the minus sign and the decimal separator. The MFK `decimal` utility converts a signed whole number with zero to two fractional digits into checked minor units. It rejects excess precision rather than truncating it. Both connectors and the CSV/TSV importer reject results outside the browser-safe integer range before persistence. Statement previews now report `2,675` and `1,000` as row errors instead of rounding to 267 or 100 minor units. Valid rows remain available for import. Leading and trailing decimal separators (`.5`, `12,`) remain supported in statements.

### Verified runtime archive

The release acceptance job uploads `mfk-<commit>` as a GitHub Actions artifact. It is separate from the three OCI archives and does not change the deployment manifest. The tarball preserves the CLI executable bit and contains the platform-specific CLI and CPython wheel, web WASM and JS/TypeScript bindings, replay catalogs, contract, version/host/commit manifest and SHA-256 checksums. These are the standalone outputs of `mfk-runtime`, not files extracted from deployed containers. Actions retention applies; this is not a permanent package registry.

From a clean checkout with the toolchain installed, reproduce the archive locally:

```sh
make MFK_PYTHON="$(uv python find 3.15)" mfk-runtime
scripts/release/package-mfk.sh target/mfk-artifacts
```

Download and unpack the Actions artifact into an empty directory. From that directory verify the archive, then inspect the source revision and replay a case:

```sh
sha256sum -c mfk-*.tar.gz.sha256
tar -xzf mfk-*.tar.gz
cd mfk
sha256sum -c SHA256SUMS
cat manifest.json
./mfk-cli replay scenarios/refunds.json REFUND-002
```

### Browser entry and concurrent writes

The browser passes normalized decimal text to MFK rather than multiplying a JavaScript number by 100. The editor still accepts a leading separator (`.5`), a trailing separator (`12,`) and an empty draft. The parser rejects unsafe integers and excess fractional digits. Existing field grouping and sub-ruble display rules remain separate: ordinary fields normalize amounts below one ruble to zero, while split editing, opening balances and reconciliation preserve individual kopecks. The reconciliation preview uses the same MFK balance utility as persistence and rejects a delta outside the safe wire range. The CSV importer has a separate compatibility decision above.

`server/tests/integration/test_financial_writes.py` races independent HTTP requests against the same ledger. Run it on SQLite with `uv run --group test pytest server/tests/integration/test_financial_writes.py`, or on a disposable local PostgreSQL cluster with `bash scripts/pgtests/run.sh -k test_financial_writes`. The checks cover batch rollback, contested refund capacity, replacement of linked identities and duplicate reconciliation attempts. They do not establish serializability for every application command.

A Monori snapshot declaring more transactions than it contains returns `incomplete_snapshot` for sessions, workbook reports, balances, opening indexes and activity. A restored reconciliation tab waits for the remaining rows, and import previews withhold refund hints until that history is available. The all-time analytics view keeps the complete ledger and supplies the last day of the current month as an explicit cutoff instead of trimming the facts before projection.

## Binary transaction pages (MFKL v2)

`GET /api/transactions` accepts `Accept: application/vnd.monori.ledger` for a private binary page. Other clients still receive JSON. Both formats share authentication, predicates, ordering, pagination and split/refund hydration. The response is not a snapshot revision. The count is advisory across concurrent writes.

The five-byte prefix `MFKL\x02` precedes a Postcard `ledger::Page` (`u32` total, then up to 5,000 rows). The positional layout of `Page`, `Row` and `Split` in `kernel/src/ledger.rs` is versioned; incompatible changes require a new version. Amounts are signed minor units. Version 2 adds `baseAmount` and `accountAmount` after `amount` in each row. Discard v1 pages, deltas and cached row records rather than decoding them with the new layout. PyO3 extracts typed attributes directly from the authenticated response objects. No financial JSON is built for this transport.

WASM owns each speculative page. `window(offset, limit, category)` selects rows in server order, filtering by parent or split category before applying the page-local offset. This is a read model, not an independent financial calculator. The signed-in light snapshot requests `application/vnd.monori.snapshot`: `MFKS`, a little-endian `u32` metadata length, JSON metadata without transaction rows, and the same newest-first MFKL packet. Full JSON snapshots remain available to compatibility clients. The existing full-history consumers materialize a page on first access. A complete unchanged fill transfers page ownership into a date-ordered Rust ledger with an ID index. Search returns positions in the canonical ascending array. Session creation attaches typed rows directly to the snapshot compiler, passing only non-transaction metadata as JSON. Overlaps, stale totals or edits during paging prevent publishing that index.
The browser may retain an encrypted MFKL page in Cache Storage. AES-GCM uses a fresh 96-bit nonce per write and a per-request key derived from the session token with HKDF-SHA256. This isolates sessions, not an attacker controlling the origin or holding the token. Logout invalidates pending writes and requests cache deletion. Storage failure is a cache miss.

For each readable entry, the browser computes a weak ETag over the plaintext packet and sends `If-None-Match`. Only a 304 from the authenticated endpoint authorizes reuse. The server still reads and serializes the whole page, including its total and linked details, before comparing the digest. When the browser advertises `X-Monori-Delta: 1` and the same user’s base is retained in the bounded 16 MiB per-process cache, a changed page can return `application/vnd.monori.delta`. An MFKD v2 patch gives the new total and an ordered sequence of references to unchanged base rows or complete replacement rows. Missing rows are dropped. Native Rust compares all fields, including splits and refunds. The browser worker applies the patch with WASM and checks the exact target digest before publishing the replacement packet. A bad patch triggers one unconditional read in the same login. An evicted base or an uneconomical patch returns the full page. This is page-relative synchronization, not an atomic revision across multiple requests.

On non-staged loads the store transfers complete older pages into the WASM ledger directly. A projection snapshot exposes the ordinary transaction array through a compatibility getter. Year bounds, report scopes, largest transaction dates, account balances, grid and session compilation can use the native ledger without invoking that getter. Direct Transactions entry paints the seed first and publishes partial Rust windows during paging. The standard table requests sorted group keys, summary amounts and filter bounds from Rust. Table and selection totals use reporting amounts; amount filters, sorting and split eligibility use transaction amounts. Positive IDs denote parents; negative IDs denote children. The second word is the incoming ID for a pair, zero for an ordinary row or transfer leg, a one-based split index for a split child, or -1 for an unpaired leg. A window resolves only its referenced IDs. Selections above 32 keys request native totals and eligibility before loading details for an explicit action. Hidden and shared-link views still use merged JavaScript rows. Mutations replacing the array invalidate its native index.

Run `make mfk-runtime` and then `node mfk/tests/ledger.mjs --million` for synthetic native-to-WASM page measurements. The harness verifies a one-comment delta, ID lookup, text matches and a 50-row window. Index time includes packet decoding and append, not Python, SQL, HTTP, hashing, storage or UI. Size estimates gzip each packet separately and exclude snapshot metadata. The delta size is for a changed page only, assuming the base is retained. The WASM high-water mark is not total tab memory. Omit `--million` on memory-constrained machines.

For complete binary fills the first full-history grid transfers the original page buffers to a dedicated report worker. The worker compiles the floor-specific grid, releases it, computes accepted balances, and retains a report session with the independent reporting floor. The temporary worker ledger is then freed. Requests for the same action share an in-flight read; the route Suspense boundary waits for the response. A new snapshot, owner change or logout terminates that worker and wakes pending readers. Browsers without workers and interrupted worker loads can calculate from the same immutable ledger using the local MFK instance. This is not zero-copy: binary buffers coexist with the main-thread table index until transfer, and the worker temporarily decodes a second ledger while building its session.

### Consistent paging (schema 0042)

Binary snapshot and transaction reads pin a database snapshot before reading `users.ledger_revision`. The response carries its decimal value in `X-Monori-Ledger`, including on a 304. Changes to accounts, bank connections, category groups, categories, budgets, transfers, transactions, splits and refund links advance the affected owners' markers in the writing transaction. PostgreSQL uses transition tables, SQLite row triggers. Treat the marker as an opaque equality token, not a row count, globally unique identifier, authentication credential or live notification cursor. A client seeing different revisions during an unchanged native fill discards that generation and retries once. A second conflict leaves history incomplete.

For ordinary unfiltered windows the server retains up to 4,096 user/revision/limit/offset keys with an ETag, count and last ordered date and ID. An authenticated conditional hit avoids recounting, hydration and serialization. Sequential misses can seek below the previous window in the same revision. Filtered requests, other processes and evicted windows can still read from the database. Restart all API processes after a database restore; do not reuse process caches across database replacements. Delta bases are independently byte-bounded and client cache data is still content checked. This is page-relative synchronization, not an operation log.
