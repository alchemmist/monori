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

- Follow [0048](../../server/migrations/versions/0048_recurring_transactions.py) across the SQLite revision, [schema fragment](../../server/schema/recurring.sql), [order](../../server/schema/order.txt), [numbered PostgreSQL SQL](../../server/postgres/0048_recurring_transactions.sql), [grants](../../server/postgres/grants/0048.sql) and [target revision](../../server/postgres/revision). Check [import tooling](../../scripts/import_postgres_0021.py), [migration ledger](../../scripts/migration_ledger.py), [packaging](../../server/pyproject.toml) and [release migration](../../scripts/release/migrate.py). Never just edit a version marker.
- For a PostgreSQL successor, extend the [shadow graph](../postgres-migration.md#postgresql-alembic-shadow-check) alongside the numbered SQL. Compare [online catalog and rollback behavior](../../scripts/pgtests/test_upgrade.py) to the [offline range](../../server/tests/unit/test_postgres_plan.py) and run `bash scripts/pgtests/contract.sh`. Keep historical files and their hashes unchanged.
- For additive columns see [0049](../../server/migrations/versions/0049_transaction_amounts.py) and [bootstrap recovery](../../server/tests/unit/test_transaction_amounts_migration.py). Test [populated upgrades](../../scripts/pgtests/test_upgrade.py) in a single transaction: deferred foreign keys can block `ALTER TABLE` until checked. Update the [fixture policy](../../server/fixtures/policy.py) for nullability, constraints and any deliberately empty fields.
- When changing a ledger writer, check [transaction edits](../../server/app/routers/transactions.py), [split refunds](../../server/app/routers/transaction_refunds.py), [account reassignment](../../server/app/routers/accounts.py) and [transfer corrections](../../server/app/transfer_service.py). The last two share `MOVE_TRANSACTION_SQL` so the account and hash change together. Invalidate only the [reporting amount](../data-model.md#transactions) on amount, date or account changes. Test rollback and import identity in `test_transaction_amount_writers.py`, and distinguish schedule edits from posted payment edits in `test_recurring.py`.
- If a field changes a serialized transaction page, audit [SQLite revision triggers](../../server/schema/ledger.sql) and [PostgreSQL triggers](../../server/postgres/0042_ledger_revision.sql), including moves between owners. Update row readers and serializers in [deps](../../server/app/deps.py), binary codec and browser decoding together. Test updates without changing the row count.
- Regenerate with `make schema-diagram`; review the diff and run `make lint-docs`. Compare fresh, upgraded and downgrade-refusal paths in [migration tests](../../server/tests/unit/test_migration.py) and [recurring example](../../server/tests/unit/test_recurring_migration.py). Use [disposable PostgreSQL](../postgres-migration.md) for dialect and role checks. Document upgrade order, data loss boundaries and recovery there and in the [model](../data-model.md).

## Change financial behavior or rendering

- Trace [application facts](../../kernel/src/monori/) into [queries](../../kernel/src/query/) and [dashboard formatting](../../kernel/src/dashboard.rs). Check [numbered obligations](../../mfk/INVARIANTS.md#numbered-obligations) before changing arithmetic. Add cases for missing months, January carry, hidden legs, tracking boundaries and linked refunds. Compare incremental and fresh results in [projection tests](../../web/src/engine/projectionUpdates.test.ts).
- For a packet change check [bindings](../../mfk/bindings/), versioning and [table layout](../../mfk/README.md#browser-budget-grid); don't edit generated `web/mfk/`. Run `cargo test --locked -p mfk-tests`, rebuild native and WASM per [development](../development.md#finance-kernel-toolchain), then `make mfk-parity`. For Budget also check `test_budget_bootstrap.py`, `App.projection.test.tsx`, `store.progressive.test.ts` and `engine/budget.test.ts`. Update the contract and [worked math](../budgeting.md).
- For a page or docked editor check [App](../../web/src/App.tsx), [sidebar](../../web/src/Sidebar.tsx) and [restored tabs](../../web/src/ui/tabPersist.ts). At widths up to 760px the first four sidebar links stay in the bottom bar; the remaining destinations are under **More**. Check fixed controls against the safe-area inset and run the [mobile visual cases](../../web/e2e/visual/screens.visual.ts) with touch enabled. Pass serializable IDs. Test cold navigation, restored detail, demo and session changes; don't require transaction hydration for a projection-only page. Use `store.restore.test.ts` and [browser tests](../../web/e2e/README.md).

## Extend ingestion

- Exchange rates: keep [CBR requests](../../server/app/bank_of_russia.py) and [refresh](../../server/app/rate_refresh.py) separate from [local lookups](../../server/app/rates.py). Parse XML bytes with `defusedxml` and reject DTDs. Verify [exact per-unit ratios](../currencies.md#bank-of-russia-publications) against the [offline bulletin](../../server/tests/unit/test_rates_cbr.py) and check manual precedence on both databases with [refresh tests](../../server/tests/integration/test_cbr_refresh.py).
- CSV statement: change [parser](../../server/app/importer.py), [preview and commit](../../server/app/routers/imports.py) and [ingestion](../../server/app/ingest.py) together. Test repeated identical rows, overlapping batches, manual Uncategorized, routing and changed predictions (`test_imports.py`, `test_rules.py`). Update [statement format](../importing.md) and [rules](../rules.md).
- Workbook: start with [spec](../../server/app/workbook/spec.py), compare parser, [reconciliation](../../server/app/workbook/reconciliation.py), apply and export. Align [web types](../../web/src/workbookTypes.ts). Check `test_workbook_import.py` and document precision and replay limits in [migration](../migration.md). Do not use a personal workbook as a fixture.
- Bank: follow [offline connector steps](../connector-guide.md). When adding a capability, align [worker protocol](../../server/app/sync_protocol.py), [API gate](../../server/app/routers/manual_sync.py), [client validation](../../web/src/syncSchemas.ts) and [support matrix](../sync-history.md#support-matrix). Exercise `test_history_contract.py`, `test_manual_sync.py` and `test_sync_stream.py` with offline fixtures. Include interruption after commit but before ACK; compare [receipts](../development.md#manual-delivery-receipts-revision-0025), not just inserted rows.

### Rehearse exact import identities

Use [ExactReplay](../../scripts/import_identity_replay.py) only on a frozen,
access-controlled copy at schema 0045 or later. Use the [read-only inventory
setup](../currencies.md#read-only-legacy-currency-inventory) to select exactly
one database. This local rehearsal stages candidates in memory. It does not
write a checkpoint, change the ledger or authorize a rehash.

Run this example from the repository root. For a real comparison, read a
complete reviewed statement from a protected file instead of pasting it into
shell history. Use one owner and assign each row its reviewed account and
explicit currency; do not infer destinations or remove duplicates.

```sh
uv run --locked --group runtime python - <<'PY'
import argparse
from monori.server.app.importer import parse_statement
from scripts.import_identity_replay import ExactReplay
from scripts.legacy_currency_inventory import read_only_ledger

line = "03.07.2026 19:48:24;;*2947;OK;-450,00;USD;-450,00;USD;;Shop;4111;Sberbank"
rows, errors = parse_statement("\n".join([line, line]))
if errors or not rows:
    raise SystemExit("Review statement parsing before replay")
for row in rows:
    row.account_id = 1
replay = ExactReplay(user_id=1, rows=rows)
with read_only_ledger(argparse.ArgumentParser(), "Cannot read frozen ledger") as ledger:
    while replay.advance(ledger, batch_size=500):
        pass
old, new = replay.legacy_matches, replay.candidate_matches
print({"legacy_only": len(old.keys() - new.keys()), "candidate_only": len(new.keys() - old.keys()),
       "changed_row": sum(old[i] != new[i] for i in old.keys() & new.keys()),
       "legacy": len(old), "candidate": len(new), "blockers": dict(replay.blockers),
       "unconfirmed_originals": replay.unconfirmed_originals})
PY
```

- The two maps associate zero-based delivery positions with transaction IDs.
  The legacy side follows [exact reservation](../../server/app/delivery_matches.py)
  without bank exclusions: in transaction ID order, take the earliest remaining
  current match, otherwise the earliest original match. The candidate side
  uses only verified current keys. Each stored row can cover only one occurrence
  per side, even across batches. This is not CSV preview's per-key counting,
  fuzzy matching, routing or a simulated commit.
- The candidate wraps the lowercase hex [legacy digest](../data-model.md#dedup-hashing)
  as SHA-256 of UTF-8 `digest|CODE` for a known, explicit, trimmed uppercase
  transaction currency. The stored digest must match the editable fields.
  No account, quote or posting substitutes for an explicit label.
- `unconfirmed_originals` counts otherwise eligible rows where `import_hash`
  differs from the current digest. [Revision 0045](../../server/postgres/0045_import_identity.sql)
  saved no independent original currency. Even if the account did not change,
  the current label cannot establish it. The staged row flags
  `original_currency_unconfirmed` and the original **cannot** reserve a candidate
  occurrence. A verified current match remains possible. An unchanged pair
  needs no second candidate.
- `blockers` counts the first reason per owner row. Inferred labels remain
  `inferred_unconfirmed`; unknown or unavailable codes are `unresolved_currency`.
  Verify `stale_current` against the original statement, including split refunds.
  Check missing or malformed originals (`invalid_original`) and deleted or
  foreign import accounts (`unscoped_original`). These rows retain legacy
  replay but produce no candidates. Differences are not instructions to insert.
  Rows without a linked owner are outside this scan; run the inventory separately.
- A page is staged before consuming positions. Reconnect to the **same frozen
  copy** using the same replay object to resume. After process loss, start over
  with the full statement; `after_id` alone cannot restore reservations. Do not
  log staged identities or match maps. See [both-engine tests](../../scripts/tests/test_import_identity_replay.py).

## Delivery and quality

[Graph inputs](../../qg.yaml) select checks. Follow [renderer commands](../quality-graph-migration.md#selective-checks-issue-745), not manual changes to the generated workflows or manifest. Check [routing tests](../../ci/tests/test_public_quality_graph.py) and `python3 scripts/check_quality_paths.py`. For preview data use the [fixture contract](../../server/fixtures/README.md); inspect [beta delivery](../../.github/workflows/pr-beta.yml) separately from required CI.

For release changes trace [admission](../../scripts/release/train.py) → [candidate](../../scripts/release/candidate.py) → [release](../../.github/workflows/github-release.yml). Require Dev browser acceptance before [migration and promotion](../../scripts/release/stages.yaml). Inspect migration verification, Prestable, soak, promotion and GitHub release in that order. Check that the [separate repair workflows](../hotfix.md) share the production write lock and still require approval. Treat writable Prestable as production data: no seed, reset or browser suite. Validate changes with [handoff tests](../../ci/tests/test_release_handoff.py) and [migration gate tests](../../scripts/release/test_migrate.py), not a live dispatch. Update [handoff instructions](../development.md#preview-and-release-handoff) when gates change.

## Change a mobile workflow

1. Identify the owner in the [workspace map](runtime.md#mobile-workspace). Follow the actual Vite alias, including settings and update hooks. Keep shared labels in [the mobile dictionary](../../mobile/common/ru.json). For dock or sheet changes check keyboard-open Save, menu accessibility, scroll restoration, both themes and the existing single bottom inset on both platforms.
2. For a new iOS action, update the typed input and result, runtime checks, Swift decoding and [allowed operations](../../mobile/ios/native/IOSGateway.swift). Validate method, path, headers and owner before sending. Review Tauri permissions if adding a command. Test malformed payloads, stale replies after logout, Demo denial, and the same feature through [Android](../../mobile/android/platform/bridge.test.js) or an explicit capability exclusion.
3. For financial changes follow the [write path](runtime.md#follow-a-mobile-write) and [persistent state checklist](#change-persistent-state). Test the same key twice, changed body, another owner, ambiguous response and failed refresh. Run `test_financial_create.py` and `test_push.py` for their respective routes. Check SQLite and PostgreSQL migration, grants and rollback notes before rollout. Never remove populated receipts to resolve a conflict.
4. From the root run `make vitest-unit vitest-components`, `make android-check` and on macOS `make ios-check`. Use `make cargo-test` for Rust changes. The test targets do not certify visual parity. For an Android Activity or packaging change follow [emulator and release checks](../../mobile/android/RELEASE.md) and `make android-smoke` with the documented prerequisites.

### Choose iOS evidence

| Question | Run or inspect | What it does not prove |
| --- | --- | --- |
| Does session logic handle rejection and races? | `make ios-test`, [Swift tests](../../mobile/ios/tests/) | Physical Keychain, Face ID or APNs |
| Do Swift requests agree with FastAPI and SQLite? | `make ios-integration`, [local ledger test](../../mobile/ios/tests/LocalLedgerTests.swift) | TLS, Tauri dispatch or UI |
| Do the keyboard, native pickers and transfers work in Demo? | `make ios-simulator`, then [Demo XCUITest](../../mobile/ios/review/Tests/Review.swift) per [Simulator instructions](../../mobile/ios/Simulator.md) | Authenticated balances or server writes |
| Does the installed app cross the HTTPS boundary? | [Disposable HTTPS run](../../mobile/ios/Simulator.md#authenticated-https-regression) and [Ledger assertions](../../mobile/ios/https-review/Ledger.swift) | Hosted OIDC, production TLS, categorized balances or signed-device behavior |
| Is the release archive structurally valid? | In a separate clean checkout, follow the [release rehearsal](../../mobile/ios/RELEASE.md) and `make ios-release-dry-run` | Signing, upload, App Review or TestFlight acceptance |

iOS checks run locally only. Neither CI nor the release train builds or publishes iOS artifacts. [Android CI](../../.github/workflows/android.yml) remains independent. Do not edit generated Xcode files or transplant Android signing and update mechanisms. Record test scope and remaining owner actions in the [verification matrix](../../mobile/ios/PROGRESS.md).
