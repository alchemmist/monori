# MFK report session reuse

Run from the repository root with frontend dependencies installed:

```sh
make mfk-web
cd web
for n in 10000 100000 1000000; do
    VITE_MFK_ROWS=$n VITE_MFK_SAMPLES=5 npx vitest run src/engine/sessionReuse.test.ts --silent=false
done
```

The default test uses 12 rows and no timed repetitions. It checks full result
parity, account and date isolation, session and execution counts, and replacement
with a different ledger of equal size. Timing is diagnostic only.

Each JSON line records eight calls in milliseconds: Analytics, account 1,
account 2, account 1 through February, account 1 again, Dashboard, Analytics,
Dashboard. Both paths use the same prebuilt native ledger and default floor.
Fresh wraps it in a new snapshot per call; shared keeps one source. This is a
control experiment, not a comparison with an older release. It includes spies
and result validation in the engine, not fixture setup, cleanup, worker messaging,
network, rendering or financial equality assertions.

## Local results

Node 26.13.1 on macOS ARM64, synthetic expenses across two months. Discard one
warmup pair, alternate execution order, sum the eight times per sequence and
report median / nearest-rank p95 in ms. With five pairs p95 is just the maximum;
these are directional measurements on a shared machine, not a latency budget.

| Rows | Fresh | Shared | Shared first Analytics median | Shared repeat account 1 median |
| ---: | ---: | ---: | ---: | ---: |
| 10,000 | 69.8 / 71.5 | 17.3 / 17.6 | 9.6 | 0.006 |
| 100,000 | 871.4 / 1111.8 | 175.4 / 197.9 | 108.3 | 0.023 |
| 1,000,000 | 10469.0 / 19013.5 | 2240.4 / 3399.3 | 1470.8 | 0.026 |

Across sizes, reuse reduced session opens from eight to one and executions from
eight to five. UTF-8 input to `Ledger.session` and `Session.execute` fell from
6,862–6,878 bytes to 1,243–1,245 bytes per sequence. This counts arguments
crossing the WASM boundary, not all JS allocations. Metadata size barely changes
with history length. No second cache or change to financial rules is warranted
by this sequence. Cold compilation and first-time projections still scale with
history size. See #776, #777 and #778 for worker and delivery, incremental
updates and cache lifetime respectively.
