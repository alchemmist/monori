# Change recipes

Run from the root after [toolchain setup](../development.md#finance-kernel-toolchain). Focused test names below are paths relative to [integration](../../server/tests/integration/) or [web/src](../../web/src/). Examples:

```sh
.venv/bin/python -m pytest -q server/tests/integration/test_live.py
make mfk-web
(cd web && npx vitest run src/store.nativePaging.test.ts)
```

## Add a financial request

1. Follow [recurring](../../server/app/routers/recurring.py) for a gated write or [transactions](../../server/app/routers/transactions.py) for separate [models](../../server/app/routers/transactions_models.py). Validate aliases, minor units, owner-scoped references and stale state. Take the write lock before correlated checks, commit once and close on failure.
2. Mount in [main](../../server/app/main.py) before the fallback. Decide whether financial invalidation and MCP exposure apply; these are **different** registration surfaces. Inspect the generated tool list, not just the route decorator. For new flags specify default, process reading it and disabled response in [configuration](../configuration.md).
3. Align [schemas](../../web/src/apiSchemas.ts), [API](../../web/src/api.ts), [types](../../web/src/types.ts), store action and UI. Preserve pending-write ordering and reject stale session results. Update the [REST contract](../api.md) and [MCP guide](../mcp.md) as applicable.
4. Exercise missing auth, foreign IDs, validation, rollback and successful refresh. Compare `test_recurring.py`, `test_live.py`, `test_mcp.py` and `store.remote.test.ts`. For dashboard preferences instead follow [layout persistence](../../server/app/routers/dashboard.py): scope by owner and compare revision, including two competing first saves (`test_dashboard.py`).

## Change persistent state

- Follow [0048](../../server/migrations/versions/0048_recurring_transactions.py) across the SQLite revision, [schema fragment](../../server/schema/recurring.sql), [order](../../server/schema/order.txt), [numbered PostgreSQL SQL](../../server/postgres/0048_recurring_transactions.sql), [grants](../../server/postgres/grants/0048.sql) and [target revision](../../server/postgres/revision). Check [import tooling](../../scripts/import_postgres_0021.py), [migration ledger](../../scripts/migration_ledger.py), [packaging](../../server/pyproject.toml) and [release compatibility](../../scripts/release/compatibility.py). Never just edit a version marker.
- If a field changes a serialized transaction page, audit [SQLite revision triggers](../../server/schema/ledger.sql) and [PostgreSQL triggers](../../server/postgres/0042_ledger_revision.sql), including moves between owners. Update row readers and serializers in [deps](../../server/app/deps.py), binary codec and browser decoding together. Test updates without changing the row count.
- Regenerate with `make schema-diagram`; review the diff and run `make lint-docs`. Compare fresh, upgraded and downgrade-refusal paths in [migration tests](../../server/tests/unit/test_migration.py) and [recurring example](../../server/tests/unit/test_recurring_migration.py). Use [disposable PostgreSQL](../postgres-migration.md) for dialect and role checks. Document upgrade order, data loss boundaries and recovery there and in the [model](../data-model.md).

## Change financial behavior or rendering

- Trace [application facts](../../kernel/src/monori/) into [queries](../../kernel/src/query/) and [dashboard formatting](../../kernel/src/dashboard.rs). Check [numbered obligations](../../mfk/INVARIANTS.md#numbered-obligations) before changing arithmetic. Add cases for missing months, January carry, hidden legs, tracking boundaries and linked refunds. Compare incremental and fresh results in [projection tests](../../web/src/engine/projectionUpdates.test.ts).
- For a packet change check [bindings](../../mfk/bindings/), versioning and [table layout](../../mfk/README.md#browser-budget-grid); don't edit generated `web/mfk/`. Run `cargo test --locked -p mfk-tests`, rebuild native and WASM per [development](../development.md#finance-kernel-toolchain), then `make mfk-parity`. For Budget also check `test_budget_bootstrap.py`, `App.projection.test.tsx`, `store.progressive.test.ts` and `engine/budget.test.ts`. Update the contract and [worked math](../budgeting.md).
- For a page or docked editor check [App](../../web/src/App.tsx), [sidebar](../../web/src/Sidebar.tsx) and [restored tabs](../../web/src/ui/tabPersist.ts). At widths up to 760px the first four sidebar links stay in the bottom bar; the remaining destinations are under **More**. Check fixed controls against the safe-area inset and run the [mobile visual cases](../../web/e2e/visual/screens.visual.ts) with touch enabled. Pass serializable IDs. Test cold navigation, restored detail, demo and session changes; don't require transaction hydration for a projection-only page. Use `store.restore.test.ts` and [browser tests](../../web/e2e/README.md).

## Extend ingestion

- Exchange rates: keep [CBR requests](../../server/app/bank_of_russia.py) and [refresh](../../server/app/rate_refresh.py) separate from [local lookups](../../server/app/rates.py). Parse XML bytes with `defusedxml` and reject DTDs. Verify [exact per-unit ratios](../currencies.md#bank-of-russia-publications) against the [offline bulletin](../../server/tests/unit/test_rates_cbr.py) and check manual precedence on both databases with [refresh tests](../../server/tests/integration/test_cbr_refresh.py).
- Paste: change [parser](../../server/app/importer.py), [preview and commit](../../server/app/routers/imports.py) and [ingestion](../../server/app/ingest.py) together. Test repeated identical rows, overlapping batches, manual Uncategorized, routing and changed predictions (`test_imports.py`, `test_rules.py`). Update [statement format](../importing.md) and [rules](../rules.md).
- Workbook: start with [spec](../../server/app/workbook/spec.py), compare parser, [reconciliation](../../server/app/workbook/reconciliation.py), apply and export. Align [web types](../../web/src/workbookTypes.ts). Check `test_workbook_import.py` and document precision and replay limits in [migration](../migration.md). Do not use a personal workbook as a fixture.
- Bank: follow [offline connector steps](../connector-guide.md). When adding a capability, align [worker protocol](../../server/app/sync_protocol.py), [API gate](../../server/app/routers/manual_sync.py), [client validation](../../web/src/syncSchemas.ts) and [support matrix](../sync-history.md#support-matrix). Exercise `test_history_contract.py`, `test_manual_sync.py` and `test_sync_stream.py` with offline fixtures. Include interruption after commit but before ACK; compare [receipts](../development.md#manual-delivery-receipts-revision-0025), not just inserted rows.

## Delivery and quality

[Graph inputs](../../qg.yaml) select checks. Follow [renderer commands](../quality-graph-migration.md#selective-checks-issue-745), not manual changes to the generated workflows or manifest. Check [routing tests](../../ci/tests/test_public_quality_graph.py) and `python3 scripts/check_quality_paths.py`. For preview data use the [fixture contract](../../server/fixtures/README.md); inspect [beta delivery](../../.github/workflows/pr-beta.yml) separately from required CI.

For release changes trace [admission](../../scripts/release/train.py) → [candidate](../../scripts/release/candidate.py) → [release](../../.github/workflows/github-release.yml). Check [Dev](../../.github/workflows/release-dev.yml) and [downstream](../../.github/workflows/release-downstream.yml) conditions, not just job names. In the staged path inspect migration verification, Prestable, soak, promotion and GitHub release in that order. Treat writable Prestable as production data: no seed, reset or browser suite. Validate changes with [handoff tests](../../ci/tests/test_release_handoff.py) and [migration gate tests](../../scripts/release/test_migrate.py), not a live dispatch. Update [handoff instructions](../development.md#preview-and-release-handoff) when gates change.
