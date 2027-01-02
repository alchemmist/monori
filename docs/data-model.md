# Data model

This diagram describes SQLite, the default store. For PostgreSQL use the
numbered migrations and grants in the [PostgreSQL guide](https://github.com/alchemmist/monori/blob/main/docs/postgres-migration.md).
See [configuration](configuration.md#the-database-file) for database selection and key storage.

`schema_sql()` in `server/app/sqlite_schema.py` assembles the canonical SQLite
schema. It starts with `server/schema.sql`, then follows `server/schema/order.txt`.
The `identities` step generates the same UID columns and triggers as migration
0035. Every other step loads a SQL file from `server/schema/`. Executing the
base file alone does not create a complete database.

Schema history lives as [Alembic](https://alembic.sqlalchemy.org/) revisions in
`server/migrations/versions/`. A fresh database is created straight from
the complete schema and stamped at the latest revision; an existing database is
upgraded through the migration chain on first connection. Databases created
before the Alembic switch (which tracked migrations with SQLite's
`PRAGMA user_version`) are adopted automatically: they are stamped at the
matching revision and upgraded from there (see the accounts migration below).

If the transaction amount columns already exist when SQLite replays 0049,
only the canonical bootstrap definitions from `server/schema/transaction_amounts.sql`
are supported. They must be the final two columns in that order, with the same
whitespace and `CHECK` expressions. `PRAGMA table_xinfo` does not expose those
checks, so matching types, nullability and defaults alone are not enough.

## Schema diagram

The diagram below is generated from the complete SQLite schema — it is the real shape
of the database, read back through `PRAGMA` after executing the schema, not a
drawing kept in sync by hand. Regenerate it with `make schema-diagram`; CI fails
if the schema changed and the diagram did not.

<!-- schema-diagram:start -->

<!-- generated from the assembled SQLite schema by scripts/gen_schema_diagram.py — run `make schema-diagram` after changing the schema -->

```mermaid
erDiagram
    category_group_types {
        INTEGER id PK
        TEXT type "required"
        INTEGER transaction_sign "required"
        INTEGER is_goal "required"
        TEXT uid "required"
    }
    category_groups {
        INTEGER id PK
        INTEGER user_id FK "-> users.id"
        TEXT name "required"
        INTEGER sort "required"
        INTEGER type_id FK "-> category_group_types.id, required"
        TEXT uid "required"
    }
    categories {
        INTEGER id PK
        INTEGER group_id FK "-> category_groups.id, required"
        TEXT name "required"
        TEXT keywords "required"
        INTEGER sort "required"
        INTEGER archived "required"
        INTEGER goal_target
        TEXT goal_status
        TEXT goal_target_date
        TEXT uid "required"
    }
    accounts {
        INTEGER id PK
        INTEGER user_id FK "-> users.id"
        TEXT name "required"
        TEXT type "required"
        INTEGER off_budget "required"
        TEXT currency "required"
        INTEGER sort "required"
        INTEGER archived "required"
        INTEGER opening_balance "required"
        TEXT opening_date
        TEXT icon "required"
        TEXT color "required"
        TEXT icon_image
        INTEGER connection_id FK "-> bank_connections.id"
        TEXT bank_ref "required"
        TEXT card_tails "required"
        TEXT uid "required"
    }
    bank_connections {
        INTEGER id PK
        INTEGER user_id FK "-> users.id"
        TEXT bank "required"
        TEXT kind "required"
        TEXT status "required"
        BLOB credentials_encrypted
        BLOB session_encrypted
        TEXT last_sync
        TEXT last_error
        INTEGER pending_account_id FK "-> accounts.id"
        TEXT created_at "required"
        TEXT updated_at "required"
        TEXT uid "required"
    }
    import_batches {
        INTEGER id PK
        INTEGER account_id FK "-> accounts.id, required"
        INTEGER connection_id FK "-> bank_connections.id"
        TEXT source "required"
        INTEGER inserted "required"
        INTEGER skipped "required"
        TEXT created_at "required"
        TEXT uid "required"
    }
    transactions {
        INTEGER id PK
        TEXT date "required"
        INTEGER amount "required"
        TEXT description "required"
        TEXT bank_category "required"
        TEXT mcc "required"
        INTEGER category_id FK "-> categories.id"
        INTEGER account_id FK "-> accounts.id, required"
        TEXT transfer_id
        TEXT comment "required"
        TEXT hash "required"
        TEXT source "required"
        INTEGER batch_id FK "-> import_batches.id"
        INTEGER hidden "required"
        TEXT currency "required"
        TEXT card "required"
        TEXT bank_operation
        INTEGER import_account_id FK "-> accounts.id"
        TEXT import_hash
        TEXT uid "required"
        INTEGER base_amount
        INTEGER actual_account_amount
    }
    splits {
        INTEGER id PK
        INTEGER transaction_id FK "-> transactions.id, required"
        INTEGER category_id FK "-> categories.id, required"
        INTEGER amount "required"
        TEXT comment "required"
        INTEGER sort "required"
        TEXT uid "required"
    }
    refund_links {
        INTEGER refund_tx_id PK, FK "-> transactions.id"
        INTEGER original_tx_id FK "-> transactions.id, required"
        TEXT part_uid FK "-> splits.uid"
    }
    transfers {
        TEXT id PK
        INTEGER user_id FK "-> users.id"
        INTEGER out_tx_id FK "-> transactions.id, required"
        INTEGER in_tx_id FK "-> transactions.id, required"
        TEXT origin "required"
        INTEGER out_category_id
        INTEGER in_category_id
        TEXT note "required"
        TEXT created_at "required"
    }
    transfer_rejections {
        INTEGER out_tx_id PK, FK "-> transactions.id"
        INTEGER in_tx_id PK, FK "-> transactions.id"
    }
    budgets {
        INTEGER category_id PK, FK "-> categories.id"
        INTEGER year PK
        INTEGER month PK
        INTEGER amount "required"
    }
    users {
        INTEGER id PK
        TEXT email "required"
        TEXT email_canonical "required"
        TEXT password_hash "required"
        TEXT created_at "required"
        INTEGER is_admin "required"
        TEXT last_login
        INTEGER default_account_id FK "-> accounts.id"
        INTEGER ledger_revision "required"
        TEXT uid "required"
        TEXT base_currency "required"
        TEXT time_zone "required"
    }
    activity_events {
        INTEGER id PK
        INTEGER user_id FK "-> users.id, required"
        TEXT kind "required"
        TEXT created_at "required"
        TEXT detail
        TEXT uid "required"
    }
    feature_usage {
        INTEGER user_id PK, FK "-> users.id"
        TEXT feature PK
        TEXT day PK
        INTEGER count "required"
    }
    oidc_identities {
        TEXT issuer PK
        TEXT subject PK
        INTEGER user_id FK "-> users.id, required"
    }
    reconcile_events {
        INTEGER id PK
        INTEGER account_id FK "-> accounts.id, required"
        INTEGER user_id FK "-> users.id, required"
        TEXT created_at "required"
        INTEGER actual_balance "required"
        INTEGER computed_balance "required"
        INTEGER delta "required"
        INTEGER adjustment_tx_id FK "-> transactions.id"
        TEXT uid "required"
    }
    sync_coverage {
        INTEGER batch_id PK, FK "-> import_batches.id"
        INTEGER user_id FK "-> users.id, required"
        INTEGER connection_id FK "-> bank_connections.id, required"
        INTEGER account_id FK "-> accounts.id, required"
        TEXT start_day "required"
        TEXT end_day "required"
        TEXT snapshot_at "required"
        TEXT evidence "required"
    }
    sync_receipts {
        TEXT attempt_id PK
        INTEGER user_id FK "-> users.id, required"
        INTEGER connection_id FK "-> bank_connections.id, required"
        INTEGER account_id FK "-> accounts.id, required"
        TEXT snapshot_at "required"
        TEXT summary "required"
        TEXT generation
    }
    sync_receipt_batches {
        INTEGER batch_id PK, FK "-> import_batches.id"
        TEXT attempt_id FK "-> sync_receipts.attempt_id, required"
    }
    sync_sources {
        INTEGER account_id PK, FK "-> accounts.id"
        INTEGER connection_id FK "-> bank_connections.id, required"
        INTEGER user_id FK "-> users.id, required"
        TEXT generation "required"
    }
    sync_requests {
        INTEGER user_id PK, FK "-> users.id"
        INTEGER connection_id PK, FK "-> bank_connections.id"
        TEXT request_key PK
        TEXT request_plan "required"
    }
    sync_leases {
        INTEGER connection_id PK, FK "-> bank_connections.id"
        TEXT token "required"
        INTEGER expires_at "required"
    }
    sync_runs {
        TEXT run_id PK
        INTEGER user_id FK "-> sync_requests.user_id, required"
        INTEGER connection_id FK "-> sync_requests.connection_id, required"
        TEXT request_key FK "-> sync_requests.request_key, required"
        TEXT lease_token "required"
        TEXT stage "required"
        INTEGER source_count "required"
        INTEGER committed_sources "required"
        INTEGER inserted "required"
        INTEGER skipped "required"
        INTEGER ordinal "required"
        TEXT window_progress
    }
    sync_schedules {
        INTEGER connection_id PK, FK "-> bank_connections.id"
        INTEGER user_id FK "-> users.id, required"
        TEXT bindings "required"
        TEXT timezone "required"
        INTEGER hours "required"
        INTEGER next_at "required"
        TEXT slot_key "required"
        TEXT outcome "required"
        INTEGER enabled "required"
        INTEGER retry_count "required"
    }
    mcp_tokens {
        INTEGER user_id PK, FK "-> users.id"
        TEXT digest "required"
    }
    transaction_selections {
        TEXT id PK
        INTEGER user_id FK "-> users.id, required"
        TEXT digest "required"
        INTEGER size "required"
    }
    transaction_selection_items {
        TEXT selection_id PK, FK "-> transaction_selections.id"
        TEXT transaction_uid PK, FK "-> transactions.uid"
    }
    transaction_rules {
        INTEGER user_id PK, FK "-> users.id"
        INTEGER revision "required"
        TEXT document "required"
    }
    announcements {
        TEXT id PK
        TEXT title "required"
        TEXT message "required"
        INTEGER sent_at "required"
        INTEGER sender FK "-> users.id"
        INTEGER recipients "required"
    }
    announcement_inbox {
        INTEGER user_id PK, FK "-> users.id"
        TEXT announcement_id PK, FK "-> announcements.id"
        INTEGER is_read "required"
    }
    dashboard_layouts {
        INTEGER user_id PK, FK "-> users.id"
        INTEGER revision "required"
        TEXT document "required"
    }
    fns_receipts {
        INTEGER user_id PK, FK "-> users.id"
        TEXT receipt_id PK
        TEXT metadata "required"
        INTEGER transaction_id FK "-> transactions.id"
        INTEGER manual "required"
    }
    exchange_rates {
        TEXT day PK
        TEXT code PK
        INTEGER numerator "required"
        INTEGER denominator "required"
        TEXT source "required"
    }
    recurring_transactions {
        INTEGER id PK
        INTEGER user_id FK "-> users.id, required"
        INTEGER account_id FK "-> accounts.id, required"
        INTEGER category_id FK "-> categories.id"
        TEXT payee "required"
        TEXT description "required"
        INTEGER amount "required"
        TEXT frequency "required"
        INTEGER interval "required"
        TEXT start_date "required"
        TEXT next_date "required"
        TEXT end_date
        INTEGER auto_create "required"
        INTEGER active "required"
        TEXT created_at "required"
    }
    recurring_occurrences {
        INTEGER recurring_id PK, FK "-> recurring_transactions.id"
        TEXT due_date PK
        INTEGER transaction_id FK "-> transactions.id"
        INTEGER reminder_pending "required"
        TEXT reminder_snapshot
    }
    push_devices {
        TEXT registration PK
        INTEGER user_id FK "-> users.id, required"
        TEXT installation "required"
        TEXT environment "required"
        TEXT topic "required"
        TEXT digest "required"
        TEXT encrypted "required"
    }
    push_outbox {
        TEXT registration PK, FK "-> push_devices.registration"
        TEXT event PK
        TEXT batch "required"
        INTEGER attempts "required"
        INTEGER available "required"
        INTEGER expires "required"
    }
    financial_create_receipts {
        INTEGER user_id PK, FK "-> users.id"
        TEXT idempotency_key PK
        TEXT request_hash "required"
        TEXT result_id "required"
    }
    onboarding_progress {
        INTEGER user_id PK, FK "-> users.id"
        INTEGER revision "required"
        INTEGER step "required"
        INTEGER completed "required"
        INTEGER skipped "required"
    }
    category_group_types ||--o{ category_groups : "type_id"
    users |o--o{ category_groups : "user_id"
    category_groups ||--o{ categories : "group_id"
    bank_connections |o--o{ accounts : "connection_id"
    users |o--o{ accounts : "user_id"
    accounts |o--o{ bank_connections : "pending_account_id"
    users |o--o{ bank_connections : "user_id"
    bank_connections |o--o{ import_batches : "connection_id"
    accounts ||--o{ import_batches : "account_id"
    accounts |o--o{ transactions : "import_account_id"
    import_batches |o--o{ transactions : "batch_id"
    accounts ||--o{ transactions : "account_id"
    categories |o--o{ transactions : "category_id"
    categories ||--o{ splits : "category_id"
    transactions ||--o{ splits : "transaction_id"
    splits |o--o{ refund_links : "part_uid"
    transactions ||--o{ refund_links : "original_tx_id"
    transactions ||--o| refund_links : "refund_tx_id"
    transactions ||--o{ transfers : "in_tx_id"
    transactions ||--o{ transfers : "out_tx_id"
    users |o--o{ transfers : "user_id"
    transactions ||--o{ transfer_rejections : "in_tx_id"
    transactions ||--o{ transfer_rejections : "out_tx_id"
    categories ||--o{ budgets : "category_id"
    accounts |o--o{ users : "default_account_id"
    users ||--o{ activity_events : "user_id"
    users ||--o{ feature_usage : "user_id"
    users ||--o{ oidc_identities : "user_id"
    transactions |o--o{ reconcile_events : "adjustment_tx_id"
    users ||--o{ reconcile_events : "user_id"
    accounts ||--o{ reconcile_events : "account_id"
    accounts ||--o{ sync_coverage : "account_id"
    bank_connections ||--o{ sync_coverage : "connection_id"
    users ||--o{ sync_coverage : "user_id"
    import_batches ||--o| sync_coverage : "batch_id"
    accounts ||--o{ sync_receipts : "account_id"
    bank_connections ||--o{ sync_receipts : "connection_id"
    users ||--o{ sync_receipts : "user_id"
    sync_receipts ||--o{ sync_receipt_batches : "attempt_id"
    import_batches ||--o| sync_receipt_batches : "batch_id"
    users ||--o{ sync_sources : "user_id"
    bank_connections ||--o{ sync_sources : "connection_id"
    accounts ||--o| sync_sources : "account_id"
    bank_connections ||--o{ sync_requests : "connection_id"
    users ||--o{ sync_requests : "user_id"
    bank_connections ||--o| sync_leases : "connection_id"
    sync_requests ||--o{ sync_runs : "user_id"
    sync_requests ||--o{ sync_runs : "connection_id"
    sync_requests ||--o{ sync_runs : "request_key"
    users ||--o{ sync_schedules : "user_id"
    bank_connections ||--o| sync_schedules : "connection_id"
    users ||--o| mcp_tokens : "user_id"
    users ||--o{ transaction_selections : "user_id"
    transactions ||--o{ transaction_selection_items : "transaction_uid"
    transaction_selections ||--o{ transaction_selection_items : "selection_id"
    users ||--o| transaction_rules : "user_id"
    users |o--o{ announcements : "sender"
    announcements ||--o{ announcement_inbox : "announcement_id"
    users ||--o{ announcement_inbox : "user_id"
    users ||--o| dashboard_layouts : "user_id"
    transactions |o--o{ fns_receipts : "transaction_id"
    users ||--o{ fns_receipts : "user_id"
    categories |o--o{ recurring_transactions : "category_id"
    accounts ||--o{ recurring_transactions : "account_id"
    users ||--o{ recurring_transactions : "user_id"
    transactions |o--o{ recurring_occurrences : "transaction_id"
    recurring_transactions ||--o{ recurring_occurrences : "recurring_id"
    users ||--o{ push_devices : "user_id"
    push_devices ||--o{ push_outbox : "registration"
    users ||--o{ financial_create_receipts : "user_id"
    users ||--o| onboarding_progress : "user_id"
```

<!-- schema-diagram:end -->

## Money

Every amount — transactions, budgets — is a **signed integer in kopecks/cents**.
A ruble value like `1 500,00` is stored as `150000`. Expenses are negative,
income positive. There is no floating-point money anywhere; rubles exist only at
the display edge. This is what lets budget totals reconcile exactly with the
ledger.

## Tables

### `onboarding_progress`

Revision 0052 adds at most one [progress record](api.md#onboarding-progress)
per user. Deleting the user deletes the row. The table starts empty; registration
and upgrades do not infer progress from ledger contents. A positive `revision`
protects concurrent edits independently of the ledger. `step` is an integer from
0 through 6. The `completed` and `skipped` flags are 0 or 1 and mutually exclusive;
only step 6 is complete. SQLite refuses a downgrade to 0051 while any rows remain.
Archive and verify them before removal or leave the feature disabled without
downgrading. No financial data is stored here.

### `exchange_rates`

Revision 0047 adds storage only. It enables no provider refresh, manual editing
or conversion. **RUB is the permanent storage pivot**, independent of each
user's reporting preference (`users.base_currency`). A quote is the exact
number of rubles per **one** unit of `code`: `numerator / denominator`.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `day` | TEXT | Valid calendar day, exactly `YYYY-MM-DD` (years 0001–9999) |
| `code` | TEXT | Three uppercase ASCII letters; the currency registry determines support |
| `numerator` | INTEGER | Positive signed 64-bit integer (`BIGINT` on PostgreSQL) |
| `denominator` | INTEGER | Positive signed 64-bit integer (`BIGINT` on PostgreSQL) |
| `source` | TEXT | Quote origin, default `cbr` |

Parse the provider decimal exactly and divide by its nominal unit count before
storage. For example, `123.45` RUB per 100 units gives `12345 / 10000`, or
`2469 / 2000` after reduction. Reject a quote if either reduced component
exceeds `9223372036854775807`; never round or pass through a float. The backend
stores Bank of Russia quotes under the publication day, not the request day.
Dated lookup uses `idx_rates_code` on `(code, day)` and never fetches quotes.
The native MFK binding converts minor units using the selected exact rates.

The primary key `(day, code)` identifies one instance-wide quote for all users.
Only an instance administrator may set a `manual` override. It replaces the
official quote for everyone, and automatic refresh must leave it untouched.
To restore the official quote, the administrator must explicitly fetch and
validate the CBR quote for that day and code, then replace both components and
set `source` to `cbr` in one update. If no valid quote is available, retain the
override. There are no personal overrides or separate copies of the old rate.

### `category_groups`

Top-level buckets that determine transaction direction and goal behavior.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `user_id` | INTEGER | → `users(id)`; owner. `NULL` only for unclaimed pre-multi-user rows |
| `name` | TEXT | unique per user |
| `sort` | INTEGER | display order |
| `type_id` | INTEGER | → `category_group_types(id)`; API `kind` comes from `type` (`income`, `expense`, `goal`). Expense and goal share sign −1. |

### `accounts`

Where money physically sits: bank cards, cash, savings. Every transaction
belongs to exactly one account.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `user_id` | INTEGER | → `users(id)`; owner. `NULL` only for unclaimed pre-multi-user rows |
| `name` | TEXT | unique per user |
| `type` | TEXT | `card` / `cash` / `savings` / `other`; default `other` |
| `icon` | TEXT | display glyph name (e.g. `wallet`, `card`, `ruble`); default `wallet` |
| `color` | TEXT | `#rrggbb` tint for the glyph and its tile; default `#5b6472` |
| `icon_image` | TEXT | optional custom icon as an image data URL; when set it overrides `icon`/`color` |
| `currency` | TEXT | default `RUB`; immutable after creation. Mixed codes prevent budget and analytics projections. |
| `off_budget` | INTEGER | `1` for tracking accounts; default `0` |
| `sort` | INTEGER | display order; default `0` |
| `archived` | INTEGER | `0`/`1`; default `0` |
| `opening_balance` | INTEGER | kopecks; default `0` |
| `connection_id` | INTEGER | → `bank_connections(id)`; the bank login this account syncs through, nullable |
| `bank_ref` | TEXT | bank-side account locator within that login; default `''` |
| `opening_date` | TEXT | ISO date, nullable |

Use [accepted movements](accounts.md#balances), not an unrestricted SQL sum,
for reconciliation.

### `categories`

The envelopes.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `group_id` | INTEGER | → `category_groups(id)` |
| `name` | TEXT | unique within its group |
| `keywords` | TEXT | pipe-separated, for import auto-categorization; default `''` |
| `sort` | INTEGER | display order; default `0` |
| `archived` | INTEGER | `0`/`1`; default `0` |

### `transactions`

The ledger.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `date` | TEXT | ISO-8601 datetime |
| `amount` | INTEGER | signed kopecks; negative = expense |
| `base_amount` | INTEGER | nullable signed amount in the user's reporting currency, in minor units |
| `actual_account_amount` | INTEGER | nullable signed override in financial account minor units |
| `description` | TEXT | default `''` |
| `bank_category` | TEXT | the bank's own label; default `''` |
| `mcc` | TEXT | merchant category code; default `''` |
| `category_id` | INTEGER | → `categories(id)`, `ON DELETE SET NULL` |
| `account_id` | INTEGER | → `accounts(id)`, NOT NULL |
| `transfer_id` | TEXT | links the two legs of a transfer; `NULL` for normal rows |
| `comment` | TEXT | default `''` |
| `hash` | TEXT | current account-scoped digest; see below |
| `source` | TEXT | `import` / `manual` / `transfer` / `adjustment` / `sync` / `sheets` / `workbook` / `recurring`; default `import` |
| `batch_id` | INTEGER | → `import_batches(id)`, `ON DELETE SET NULL`; nullable, including older statement imports |

Revision 0049 reserves two independent 64-bit integers (`BIGINT` on PostgreSQL).
Both default to `NULL` on new and existing rows. A `NULL` reporting amount means
unpriced. A `NULL` `actual_account_amount` means no override, distinct from
an explicit zero. This optional user-entered amount records what the bank
actually posted in account minor units for a foreign-currency transaction:
negative for an expense, positive for a refund or income. It does not replace
the original amount or currency, determine `base_amount` or set a shared rate.

For example, on a USD account a 3,000 TRY purchase can post as −100 USD
(`amount = -300000`, `actual_account_amount = -10000`). A full 3,000 TRY
refund can post as +97 USD (`amount = 300000`, `actual_account_amount = 9700`).
Both transactions retain `currency = TRY`. The refund's bank credit is
independent of the original debit.

Legacy inserts leave both columns `NULL`, including payments created from a
recurring schedule. Changing a posted transaction's amount, date or account
clears `base_amount` in the same update. This includes account reassignment,
transfer account corrections and the remainder of a split refund. Editing a
schedule does not change posted payments. Metadata changes and links without
moves preserve the value. Refund extraction still leaves the parent's hash
intact and hashes the new credit separately. Legacy writers neither change
`actual_account_amount` nor infer a credit from a purchase or a split.

This is invalidation only: no history inference, backfill, API fields, valuation
or change to balances, reports or deduplication. Require immutable account
currencies and schema 0049 before deploying these writers. Drain older writers
before any population. Keep mixed writes and signed bank postings disabled
until writers validate edits, moves and refunds without reinterpreting a
saved amount in different units or allocating it across splits implicitly.
Run the read-only historical valuation preflight only on a protected copy.

Indexes: `date`, `hash`, `category_id`, `account_id`.

A **transfer** between your own accounts is two linked rows sharing a
`transfer_id`: a negative leg on the source account and a positive leg on the
destination. Both are uncategorized, so a transfer never counts as income or
expense in analytics — this is enforced by construction, not by convention.

### `financial_create_receipts`

Revision 0051 adds an empty table keyed by `(user_id, idempotency_key)` for
[manual create retries](api.md#retrying-financial-creates). Under the database
write lock, the API checks the receipt before resolving accounts and commits a
new receipt together with the transaction or linked pair. `request_hash` is
SHA-256 of compact, sorted JSON containing the operation and validated fields
with defaults, not `tx_hash`. Preserve this representation across upgrades.
`result_id` stores the original transaction or transfer ID as text, not the body.
There is no expiry or ledger foreign key: edits and deletions must not allow a
retry to recreate money. Deleting the user cascades to their receipts. SQLite
refuses downgrade to 0050 while receipts exist.

### `recurring_transactions` and `recurring_occurrences`

Leave `MONORI_RECURRING` unset until reconciliation and the scheduling UI ship
so imports and sync cannot duplicate scheduled payments. Without `MONORI_RECURRING=1`,
authenticated schedule and reminder requests return HTTP 409. No background job
processes due dates.

`GET /api/recurring` is read-only. `POST /api/recurring/process` handles up to
200 occurrences per request through today's date in `users.time_zone` (IANA,
default UTC). An invalid stored zone returns HTTP 409 without processing any
occurrences. Retry while `materializationTruncated` is true. Both modes require
a nonzero amount because its sign determines the category direction. A scheduled
category and its group cannot change direction while referenced.
Monthly and yearly schedules preserve the original day or month-end.

Automatic payments create transactions with source `recurring`. Manual schedules
return `dueReminders` keyed by `recurringId` and `dueDate` on every GET, even
after the last due date. The owner can acknowledge one with an idempotent
`DELETE /api/recurring/{recurringId}/reminders/{dueDate}`. The occurrence remains
recorded so retries cannot recreate it.

A schedule owns one occurrence per due date. A payment can belong to at most
one occurrence. Deleting the payment clears the link without erasing history;
deleting the schedule removes its occurrences but keeps ledger entries.
Deleting the account cascades to schedules and occurrences even when the
transactions are reassigned.
`reminder_snapshot` stores JSON details for pending reminders independently of
later changes to the schedule. See the [preview upgrade](https://github.com/alchemmist/monori/blob/main/server/fixtures/README.md)
for the limits of reconstructing older reminders.

### `push_devices` and `push_outbox`

Revision 0050 starts empty. A device belongs to one user and installation UUID.
The unique digest binds the APNs token to its environment and topic. The token
itself is Fernet-encrypted with the same key as bank sessions; protect both
backups and keys. A new registration ID fences pending work from token rotation.
Deleting the user cascades to devices and deleting a device cascades to its work.

One row per registration and event type holds an opaque batch ID, attempts,
next attempt and expiry (Unix seconds), not alert contents. Delivery is best
effort. Preserve inbox entries and recurring reminders as the source of truth.
Keep delivery disabled on restored copies until consent is re-established.

### `budgets`

One assigned amount per category per month.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `category_id` | INTEGER | → `categories(id)`, `ON DELETE CASCADE` |
| `year` | INTEGER | |
| `month` | INTEGER | 1–12 (checked) |
| `amount` | INTEGER | kopecks |

Primary key is `(category_id, year, month)`, so there is at most one cell per
category-month. A cell with amount `0` is deleted rather than stored.

### `bank_connections`

One bank login owned by a user. Any number of accounts link to a connection via
`accounts.connection_id`, each carrying its own bank-side locator in
`accounts.bank_ref` (for T-Bank: the id from the cabinet's
`/mybank/operations/?account=<id>` link). A sync logs in once per connection and
pulls every linked account in turn. Secrets are stored encrypted with
`MONORI_ENCRYPTION_KEY` and are never serialized.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `user_id` | INTEGER | → `users(id)` |
| `bank` | TEXT | connector bank, e.g. `tbank` |
| `kind` | TEXT | connector mechanism, e.g. `playwright` |
| `status` | TEXT | `disconnected` / `connected` / `awaiting_sms` / `error` |
| `credentials_encrypted` | BLOB | Fernet-encrypted connector credentials, nullable |
| `session_encrypted` | BLOB | Fernet-encrypted browser session (profile archive), nullable |
| `last_sync` | TEXT | ISO datetime of the last successful standard sync, not verified coverage |
| `last_error` | TEXT | last sync error message, nullable |
| `created_at` / `updated_at` | TEXT | ISO datetimes |

### `import_batches`

A connector delivery may produce several batches when rows route to separate
accounts. A connector source batch can exist even if no transaction was inserted.
[Statement batches](importing.md#statement-batches) record the original counts
per destination only when at least one row was inserted.

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `account_id` | INTEGER | → `accounts(id)`, `ON DELETE CASCADE` |
| `connection_id` | INTEGER | → `bank_connections(id)`, `ON DELETE SET NULL`; `NULL` for statement and workbook batches |
| `source` | TEXT | `import` (statement), `sync`, `manual_period` or `workbook` |
| `inserted` / `skipped` | INTEGER | counts for the run |
| `created_at` | TEXT | ISO datetime |

### Period sync records

- `sync_sources` identifies the current generation of each account binding.
  `sync_coverage` records verified dates per source batch, not per destination.
- `sync_requests` freezes intent, dates and attempt IDs. `sync_receipts` and
  `sync_receipt_batches` connect committed delivery summaries to their batches.
- `sync_leases` fences concurrent workers. `sync_runs` stores progress, not
  browser state or answers. A lost lease can make a run appear interrupted.
- `sync_schedules` stores owner consent, the next slot and its retry budget.
  No row means no schedule. Keep the scheduler off during restores.

See the [period contract](development.md#offline-period-connector-contract)
for coverage invalidation and replay rules.

### `users`

In-app accounts that sign in to monori (issue #34). Passwords are stored only as
Argon2 hashes. Accounts and category groups carry `user_id`. Scope transactions
through accounts and budgets through categories and groups. Connections have
their own `user_id`. New users get a **Cash** account; registration does not
assign [unowned legacy data](configuration.md#existing-installations-and-unowned-data).

| Column | Type | Notes |
| -------- | ------ | ------- |
| `id` | INTEGER PK | |
| `email` | TEXT | unique, stored lowercased |
| `password_hash` | TEXT | Argon2 hash; the plaintext is never stored |
| `created_at` | TEXT | ISO datetime |
| `base_currency` | TEXT | Reserved reporting currency, default `RUB` for new and existing users |

## Referential behavior

- Deleting a **category** sets `category_id` to `NULL` on its transactions (they
  become uncategorized) and cascade-deletes its budgets. Moving the transactions
  to another category instead is `POST /api/categories/{id}/merge` — the only
  path that does so, and the one that enforces the income/expense invariant. If
  the category is referenced by a split part, deletion is refused until those
  parts are moved with that merge operation.
- Deleting a **group** is refused while it still has categories.
- Deleting an **account** reassigns its transactions to another account
  (`?reassignTo=`). Since every transaction must belong to an account, deleting a
  non-empty account without a target is refused, and the last remaining account
  cannot be deleted.
- These rules mean a delete never silently loses transactions — they are kept,
  just uncategorized or moved.

## Accounts migration

Databases created before accounts existed are upgraded on first connection: a
default **T-Bank** account is created and every existing transaction is
backfilled onto it, so current data behaves exactly as before. The migration
rebuilds the `transactions` table to add the NOT NULL `account_id`; Alembic's
version table ensures it runs only once. This is not a fresh database seed.

## Dedup hashing

`tx_hash` in `server/app/importer.py` computes SHA-256 over the UTF-8 bytes of
`account_id|date_iso|amount_kop|description`. Do not treat this as a unique key.
Keep original `import_account_id` and `import_hash` distinct from editable row
values. See [statement multiplicity](importing.md#deduplication).

## Backups

Back up `monori.db` with SQLite's online backup API, or stop the application
before copying the database and any existing WAL sidecar. Keep the matching
`.encryption_key` and `.auth_secret` files beside the database. If these secrets
are supplied through `MONORI_ENCRYPTION_KEY` or `MONORI_AUTH_SECRET`, preserve
the configured values separately. Losing the encryption key makes saved bank
credentials, sessions and device tokens unreadable; losing the auth secret invalidates login
tokens.

Store private migration snapshots in `.local-data/`, which is ignored by Git.
Keep independent databases in separate subdirectories instead of overwriting
`server/data/monori.db`. Include historical backups and matching secrets.
The development data in `server/data/`, root `.env`, and `deploy/.env` are also
local files: a fresh clone does not restore them. Transfer them separately
through secure storage, and never commit databases, bank browser profiles,
debug captures, or secrets.

Before removing a snapshot's old location, verify the copied files and database
integrity. If Syncthing manages that location, pause the folder, copy and verify
its contents, update the folder path while paused, then resume synchronization
and verify its status. Delete the old copy only after Syncthing uses the new
path, so cleanup does not propagate as deletion to another device.

To restore a snapshot, stop the destination application and preserve its current
data separately. Restore the selected database and its matching secrets together,
then verify that the application can open the data. Do not combine unrelated
databases by replacing individual files.

A backup/restore UI is planned in issue #28.
