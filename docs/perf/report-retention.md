# Report retention and ledger storage

## In-memory reports

Run `make mfk-web`, then from `web/` run:

```sh
npx vitest run src/engine/memory.test.ts --execArgv=--expose-gc --silent=false
```

Without exposed GC the test uses a smaller fixture and checks financial results
without reporting memory. The diagnostic uses 500 rows, one initial query,
512 more date scopes, 32 alternating floors and 32 replacement snapshots.
At each checkpoint it requests three collections with event-loop turns and
samples V8 heap used and the capacity of the main WASM linear memory. Neither
is a live object count. WASM capacity can grow without shrinking after free.

Medians of three fresh Node 26.13.1 processes per version on macOS ARM64,
using the same probe with the original and modified engine. Values in MiB.

| Checkpoint | JS before | JS after | WASM before | WASM after |
| --- | ---: | ---: | ---: | ---: |
| Initial | 55.8 | 55.8 | 1.5 | 1.5 |
| Scopes | 59.6 | 57.0 | 1.5 | 1.5 |
| Floors | 56.4 | 56.4 | 9.0 | 1.5 |
| Replacements | 56.5 | 56.5 | 9.5 | 9.0 |

Each parsed projection and analytics map now holds at most 64 results per book;
the active worker client separately retains at most 64 completed responses.
This FIFO policy bounds entry counts, not bytes. Pending requests remain
coalesced outside eviction. The probe exercises the synchronous engine, not
worker memory. Repeated queries beyond the bound may recompute; 64 leaves
room for ordinary navigation, not a measured optimum. A floor change releases
an existing local session without forcing lazy creation. Replaced snapshots
may still be in use, so their sessions remain subject to GC and the burst of
replacements still increases WASM capacity.

## Persistent storage

Use the isolated production build and demo account from `tools/frontend-perf`.
Pass the final unfiltered Transactions counter (not the raw row count, since
transfer pairs are grouped). From that directory, with `PERF_BASE_URL` set:

```sh
node storage.mjs TOKEN_FILE 1696
```

Chromium, local Vite preview and FastAPI with SQLite, 1,744 rows. Three pairs
in alternating order, new context for each cold visit followed by a reload.
Medians to the final counter in milliseconds, including counter animation:

| Store | Cold | Reload | Older page HTTP responses on reload |
| --- | ---: | ---: | --- |
| Cache Storage | 1432 | 1362 | One 304 |
| SQLite OPFS | 1423 | 1365 | None |

Both cold paths fetched one older page. Matching SQLite revisions saved the
validation request but did not materially improve this workload. A warm counter
is not a complete report session. Keep SQLite opt-in. The Chromium
`sqlite-opfs.spec.ts` test covers revision replacement, scrolling and logout;
`ledgerCache.test.ts` and `sqlitePages.worker.test.ts` exercise encrypted
record validation, corrupt or missing pages and storage failures.
