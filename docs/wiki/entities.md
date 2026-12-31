# Entity lookup

Search by UI term, wire name or storage name. [Symptoms](symptoms.md) starts from failures instead.

| Entity or alias | Start here | Relevant source |
| --- | --- | --- |
| `io.monori.app`, `ANDROID_RELEASE`, `android-latest.json` | [Signing and updater contract](../../mobile/android/RELEASE.md) | [APK verifier](../../scripts/android/contract.py), [publisher](../../scripts/android/publish.py) |
| `monori.server.app`, FastAPI, SPA fallback, lifespan | [Boundaries](runtime.md) | [main](../../server/app/main.py), [server dependencies](../../server/pyproject.toml) |
| Mantine, Zustand, `useStore`, tabs | [Development](../development.md#tech-stack) | [Root](../../web/src/Root.tsx), [store](../../web/src/store.ts), [tab persistence](../../web/src/ui/tabPersist.ts), [packages](../../web/package.json) |
| `SnapshotResponse`, `MFKS`, `LedgerPage`, `X-Monori-Ledger`, `ETag` | [Read paths](runtime.md#two-read-paths) | [serialization](../../server/app/deps.py), [client](../../web/src/ledgerTransport.ts) |
| iOS `MobileSession`, URLSession | [iOS transport](runtime.md#ios-transport) | [Swift session](../../mobile/ios/native/MobileSession.swift) |
| `live`, `X-Monori-Tab`, `/api/changes` | [Refresh](runtime.md#writes-and-invalidation) | [poll](../../server/app/live.py) |
| MFK, `monori_mfk`, `mfk_wasm`, `BudgetBasis`, `MFKB`, `MBV2` | [Wire contracts](../../mfk/README.md) | [workspace](../../Cargo.toml), [kernel](../../kernel/src/lib.rs), [bindings](../../mfk/bindings/) |
| Envelope, assignment, available, carry, goal | [Math](../budgeting.md#how-the-math-works) | [query](../../kernel/src/query/budget.rs), [editor](../../web/src/pages/useBudgetEditor.tsx) |
| `category_group_types`, sign, category, keyword | [Rules](../rules.md) | [groups](../../server/app/routers/groups.py), [rules](../../server/app/rules.py), [history](../../server/app/rule_history.py) |
| Account, tracking, `off_budget`, opening, reconcile | [Accounts](../accounts.md#tracking-accounts) | [router](../../server/app/routers/accounts.py), [native balances](../../server/app/finance.py) |
| PostgreSQL Alembic, Squawk | [Shadow range and recovery](../postgres-migration.md#postgresql-alembic-shadow-check) | [Runner](../../server/postgres/graph/runner.py), [contract](../../scripts/pgtests/contract.sh) |
| `LEGACY_TRANSACTION_SELECT`, `LEGACY_SNAPSHOT_TRANSACTION_QUERY`, `baseAmount`, `accountAmount`, `actualAccountAmount` | [Currency compatibility](../api.md#currency-compatibility) | [Snapshot projection](../../server/app/deps.py), [paging](../../server/app/routers/transaction_pages.py), [strict client schemas](../../web/src/apiSchemas.ts) |
| `transactions.base_amount`, `actual_account_amount` | [Reporting amount vs signed bank posting](../data-model.md#transactions) | [SQLite storage](../../server/schema/transaction_amounts.sql), [PostgreSQL upgrade](../../server/postgres/0049_transaction_amounts.sql), [migration tests](../../server/tests/unit/test_transaction_amounts_migration.py), [writer tests](../../server/tests/integration/test_transaction_amount_writers.py) |
| Transfer pair, hidden leg, conversion | [Transfers](../accounts.md#transfers) | [matching](../../server/app/transfer_match.py), [writes](../../server/app/transfer_service.py) |
| Split `uid`, `partUid`, refund | [Refunds](../transactions.md#refunds) | [validation](../../server/app/routers/transaction_refunds.py), [store](../../web/src/store/refunds.ts) |
| SQL filter, selection, private transaction link | [SQL](../transactions.md#sql-filter), [links](../transactions.md#private-transaction-links) | [worker](../../web/src/transactionSql.worker.ts), [owner checks](../../server/app/routers/transaction_links.py) |
| Dashboard layouts, widgets, annual report | [Analytics](../dashboard-analytics.md) | [layout](../../server/app/routers/dashboard.py), [client](../../web/src/pages/useDashboardLayout.ts), [projections](../../kernel/src/dashboard.rs) |
| `base_currency`, `exchange_rates`, `accountPicker` | [Currency constraints](../currencies.md) | [registry](../../server/app/currencies.py), [storage](../../server/schema/exchange_rates.sql) |
| `currency_valuation_preflight`, `inferred_unconfirmed` | [Operator runbook](../currencies.md#read-only-historical-valuation-preflight) | [preflight](../../scripts/currency_valuation_preflight.py), [classification](../../scripts/legacy_currency_inventory.py), [tests](../../scripts/tests/test_currency_valuation_preflight.py) |
| CBR, `parse_cbr`, `fetch_cbr`, `refresh`, `StoreStats`, `missing_days`, `backfill`, `BackfillResult`, `BackfillFailure` | [Bank of Russia publications](../currencies.md#bank-of-russia-publications) | [provider](../../server/app/bank_of_russia.py), [refresh](../../server/app/rate_refresh.py), [rates](../../server/app/rates.py), [offline examples](../../server/tests/unit/test_rates_cbr.py) |
| `MONORI_RECURRING`, `time_zone`, `recurring_occurrences`, `processRecurring` | [Schedule API](../api.md#recurring-payments) | [client](../../web/src/transactionsApi.ts), [process](../../server/app/routers/recurring.py), [tables](../../server/schema/recurring.sql) |
| `legacy_currency_inventory.py`, `--import-identities`, `import_account_id` | [Exact statement inventory](../currencies.md#exact-statement-identity-inventory) | [operator command](../../scripts/legacy_currency_inventory.py), [live counts](../../server/app/delivery_matches.py), [tests](../../scripts/tests/test_legacy_currency_inventory.py) |
| `ImportPanel`, CSV, `import_hash`, `bank_operation`, batches | [Identity](../importing.md#deduplication) | [parser](../../server/app/importer.py), [ingest](../../server/app/ingest.py) |
| XLSX, workbook, spreadsheet migration | [Import guarantees](../migration.md#what-the-importer-guarantees) | [spec](../../server/app/workbook/spec.py), [apply](../../server/app/workbook/apply.py), [export](../../server/app/workbook/export.py) |
| FNS, receipts, `fns_sms_start`, `fns_sms` | [Import](../importing.md) | [sign-in](../../server/app/connectors/fns.py), [CAPTCHA](../../server/app/connectors/fns_captcha.py), [matching](../../server/app/fns.py), [decisions](../../server/app/routers/fns_receipts.py) |
| T-Bank, Yandex Pay, Split, `bankRef`, `MONORI_MANUAL_PERIODS` | [Support matrix](../sync-history.md#support-matrix) | [adapters](../../server/app/connectors/), [source selection](../../server/app/routers/sync_claims.py) |
| `MONORI_CONNECTIONS_READ_ONLY`, `MONORI_SYNC_URL`, runner, lease, ACK, coverage, schedules | [Sync path](runtime.md#import-and-sync) | [protocol](../../server/app/sync_protocol.py), [lease](../../server/app/sync_lease.py), [coverage](../../server/app/sync_coverage.py) |
| `MONORI_DB`, `MONORI_DATABASE_URL`, Alembic | [Schema changes](changes.md#change-persistent-state) | [selection](../../server/app/db.py), [adapter](../../server/app/pg_runtime.py) |
| JWT, `MONORI_AUTH_SECRET`, retired `MONORI_API_TOKEN`, SSO, [Android callback](../../web/src/components/androidReturn.ts) | [Policy](../configuration.md#api-authentication) | [sessions](../../server/app/security.py), [OIDC](../../server/app/routers/oidc.py) |
| `MONORI_ENCRYPTION_KEY`, bank sessions | [Backups](../data-model.md#backups) | [crypto](../../server/app/crypto.py) |
| `MONORI_ADMIN_EMAILS`, usage, announcements, SQL console | [Configuration](../configuration.md) | [admin](../../server/app/admin.py), [announcements](../../server/app/routers/announcements.py), [PG console](../../server/app/pg_console.py) |
| MCP, personal token, finance tools | [Connect and revoke](../mcp.md) | [tokens](../../server/app/routers/mcp_access.py), [catalog](../../server/app/mcp_server.py) |
| `actual_account_debit` (earlier 0049 preview only) | [Guarded rename](../../server/fixtures/README.md#trusted-pr-beta) | [Preview startup](../../server/fixtures/preview.py) |
| Golden Dataset, Household, `/demo`, `MONORI_DEMO_MODE`, Add demo data | [Fixture ownership](../../server/fixtures/README.md) | [fixtures](../../server/fixtures/), [demo](../../web/src/demo/) |
| `m-back-diff`, mutmut, `also_copy` | [Mutation workspace](../development.md#test) | [staging](../../scripts/mutmut.sh), [test selection](../../pyproject.toml) |
| QG, train, admission, Prestable, preview | [Delivery](changes.md#delivery-and-quality) | [graph](../../qg.yaml), [release scripts](../../scripts/release/) |
