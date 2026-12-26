# Financial projection changes

Build the bindings with `make mfk-web`, then run from `web/`:

```sh
VITE_MFK_ROWS=10000 VITE_MFK_SAMPLES=7 npx vitest run src/engine/projectionUpdates.test.ts --silent=false
```

The default test runs the same sequence with four background rows. Each step
compares the packed budget table and the complete parsed projection (including
analytics) against an independent snapshot with a fresh transaction array.
Explicit February balances check December carryover and a later linked refund.
The paired timings cover only `budgetTable` calls, not data construction,
`project`, assertions or rendering. Reuse runs first. The control bypasses the
same-identity grid cache; both use the same Rust engine, not independent
implementations of the financial rules.

## Local medians in milliseconds

Node 26.13.1 on macOS ARM64, one discarded sequence then seven measured.
Start with 10,000 background rows and one December purchase. Each sequence warms
the original grid once. Transfers span New Year and the February credit links
back to the edited December purchase.

| Change | Existing grid path | Fresh grid |
| --- | ---: | ---: |
| Edit assignment | 0.053 | 24.394 |
| Delete assignment | 0.070 | 23.907 |
| Restore assignment | 0.054 | 24.664 |
| Edit purchase | 24.132 | 24.400 |
| Add transfer | 24.194 | 24.150 |
| Add refund | 24.064 | 24.284 |
| Remove refund | 24.483 | 24.047 |
| Remove transfer | 24.568 | 24.586 |
| Delete purchase | 24.085 | 23.874 |
| Roll back to original snapshot | 0.057 | 23.909 |

Assignment changes reuse compiled facts but still calculate the requested
months. Rollback restores the original array identity. Replacing transactions
requires a rebuild even for a single edit; transport deltas do not change that.
No transaction-level incremental path is enabled by these results. Any future
candidate must pass the same sequence, including removals and rollback, before
its performance is compared. These are local engine timings, not browser SLAs.
