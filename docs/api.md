# REST API

Paths use `/api`. Amounts normally use integer minor units. JSON fields usually
use `camelCase`; import rows use `bank_category` and Rules preview transactions
use `account_id` and `category_id`. Exceptions include form login, file transfers
and negotiated binary responses.

## Authentication

`POST /api/auth/demo` with `X-Monori-Demo: 1` opens the [isolated demo](configuration.md#environment-variables) without credentials. Send a previous demo bearer to resume. Returns `{token, writable, asOf}` with `Cache-Control: no-store`. Use the bearer for `GET /api/auth/me` and financial APIs. It is not a user JWT. Disallowed operations return 403; expired tokens return 401. A full writable pool returns 503.

`POST /api/demo-data` takes no body and requires a **personal** login. It appends the Golden Dataset in one transaction and returns `{imported, transfers, skipped}`. An existing complete copy returns zero counts; incompatible imports return 409.

Private budget routes require a user JWT. The currency catalog, login entry
points and OpenAPI helpers are public. [MCP](mcp.md) uses personal tokens.
[SSO-only policy](configuration.md#api-authentication) disables registration
and password sign-in (403). Under the default policy:

- **`POST /api/auth/register`** — body `{email, password}` (password ≥ 8 chars).
  Creates a user (Argon2-hashed password) and returns `{id, email, createdAt}`.
  `409` if the email is already registered, `400` on a bad email/short password.
  A new user starts with a default **Cash** account. Registration does not
  [claim old records](configuration.md#existing-installations-and-unowned-data).
- **`POST /api/auth/token`** — OAuth2 password grant (form-encoded `username` =
  email, `password`). Returns `{access_token, token_type: "bearer"}` — a JWT
  valid for 7 days — or `401`. The failure `detail` names the field at fault:
  `no account is registered for this email` vs `incorrect password`, so the
  sign-in form can point at it. This trades away enumeration resistance — the
  endpoint confirms which addresses are registered.
- **`GET /api/auth/me`** — with `Authorization: Bearer <access_token>`, returns
  the current user; `401` if the token is missing, malformed, or expired.

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/auth/token \
  -d 'username=you@example.com&password=...' | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/snapshot
```

All routes below are scoped to the authenticated user: they see and mutate only
that user's accounts, groups, categories, transactions, budgets, and
connections. Foreign IDs can appear missing (`404`) or invalid (`400`) depending on the operation. The legacy
`MONORI_API_TOKEN` instance-wide guard is retired.

## Push devices

Use the signed-in user's bearer, not a demo or MCP token. Persist a random UUID
per app installation; do not put the APNs token in a URL.

- `PUT /api/push/devices/{installation_id}` opts this installation in after OS permission. Send exactly `{"token":"<lowercase hex>","environment":"sandbox"}` or use `production` for a production entitlement. Send fresh APNs bytes (16–256 bytes before hex encoding) whenever the token changes. Repeating a registration refreshes it without duplicating alerts. Mismatched environments and invalid input return 422, disabled delivery returns 503, and a token registered to another user or more than ten installations returns 409. Registration cannot transfer someone else's subscription.
- `DELETE /api/push/devices/{installation_id}` takes no body. Call before logout or account switch and on opt-out. It remains available when delivery is disabled. A missing or foreign installation is a no-op. An offline request does not revoke a subscription. iOS clears local credentials immediately and retries pending revocation on the same owner’s next sign-in. Both operations return 200 `{"ok":true}` on success.

Generic APNs alerts carry a top-level `event` of `announcement` or
`recurring_reminder`, never announcement text, identifiers or financial data.
Refresh the signed-in user's inbox or reminders; delivery neither marks messages
read nor acknowledges reminders. [Server setup and limits](configuration.md#apns-delivery).

## Conventions

- Create endpoints return `{"id": <new id>}`.
- Update/delete endpoints return `{"ok": true}`.
- Validation failures from the schema return `422`; semantic conflicts return
  `400`, `404`, or `409` with a `detail` message.

## Currency compatibility

This API does not advertise multi-currency valuation. Treat a missing capability
as disabled, even when the currency catalog is available or quotes are stored.
User responses omit `baseCurrency`. Snapshots omit `baseCurrency` and `rates`;
accounts retain `currency` and `openingBalance` without `openingBaseAmount`.

Registration, `GET` and `PATCH /api/auth/me`, admin user creation and detail
use the same legacy user fields. `PATCH /api/auth/me` rejects `baseCurrency`.
Password and OIDC sessions read the local user's reporting preference with
their identity. It is not a token claim, an identity-provider setting or a
capability. A stored preference alone never requests valuation. A non-text
preference in SQLite is unavailable for valuation but does not prevent sign-in
or profile reads. Identity fields still require valid values, including a
`0` or `1` admin flag.

Snapshots and transaction pages return the original signed `amount`. JSON omits
transaction `currency` when the stored label is empty. Neither JSON nor binary
ledger reads use the [reserved amounts](data-model.md#transactions). A signed
bank posting (`actual_account_amount`) is distinct from a computed account value.
Transaction creation and patch requests reject `actualAccountAmount`,
`accountAmount` and `baseAmount` with `422`.

### Internal valuation contract (not served over HTTP)

`ledger_read` yields no projection and opens no connection unless a trusted
caller confirms **both** server readiness and client compatibility. No request,
environment setting or stored preference selects this representation. Public
routes, admin and sign-in responses, binary frames and caches still use the
legacy contract.

The reporting currency comes from the user's row **inside the pinned read**,
not the earlier authentication result. For example, if the preference changed
from RUB to EUR before the read began, the user, openings and transaction
values must agree on EUR. An absent, blank or unrecognized code cannot fall
back to RUB. The database default for a newly created user is not a fallback.

The internal read binds `user()`, `snapshot()` and `page()` to one principal
and one read-only database snapshot. They cannot be used after the context
closes. It checks all owned history, including hidden rows, once per context.
A blank or unknown denomination, missing dated quote, unsafe amount or
missing or stale `base_amount` blocks the whole projection, even for a light
snapshot. The check never substitutes today's rate, guesses a historical
currency from current account metadata or writes a computed value back.

- Users and snapshots have `baseCurrency`. Each snapshot gets its own list of
  immutable `rates`: the latest quotes through today, with exact decimal strings
  for `numerator` and `denominator`, plus `code`, `day`, `source` and `stale`.
- `openingBaseAmount` uses the opening date. Only SQL `NULL` falls back to the
  first transaction date for the account or, if there are no transactions,
  today. A blank or invalid date blocks the read, even for a zero opening.
  `openingBalance` remains native.
- Snapshot and page transactions keep their signed `amount` and `currency`.
  `baseAmount` must match MFK conversion on the transaction date. The effective
  `accountAmount` uses the independent signed `actualAccountAmount` when present,
  including zero. Opposite nonzero signs block the read. Only a missing posting
  omits the field and triggers MFK conversion of the original amount using quotes
  available on that date. A refund has its own posting, not the negation of the
  original debit.

This check is not a per-request readiness probe. Opening a context scans the
user's transactions and stored quote history, then keeps verified amounts in
memory for the read. Subsequent windows reuse those amounts. Opening a new
context for each HTTP page would repeat the full scan; keeping one open across
requests would retain a database snapshot. Neither is a rollout strategy.
The dormant projection needs only the existing valuation storage, conversion
support and legacy loaders. Activation still requires writer drain, backfill,
identity cutover, coordinated client and binary/cache migration, and a bounded
readiness check tied to the ledger revision, historical quote changes, base
currency and backfill or valuation freshness. A fixed number of SQL statements
does not bound setup time or memory.

## Onboarding progress

`GET /api/onboarding?owner_id=42` requires a personal login and the matching
user ID from `/api/auth/me`. A different owner returns `403`. Unless the API
has `MONORI_ONBOARDING=1`, both reads and writes return `409` for authenticated
requests. This flag enables storage only, not a first-run screen.

The first read returns `{"revision":0,"step":0,"completed":false,"skipped":false}`
without inserting a row. This is also the default for existing users. Do not
use it to decide who should see a wizard. Reads use `Cache-Control: no-store`.

`PUT /api/onboarding?owner_id=42` replaces the four fields. For example,
`{"revision":0,"step":2,"completed":false,"skipped":true}` pauses at categories.
Steps 0–5 are welcome, account, categories, transaction, goal and summary.
Use `skipped: false` to resume or revisit. Only step 6 sets `completed: true`;
it cannot be skipped. Inconsistent states and extra fields return `422`.

The response contains the saved state with its revision incremented. On `409`
for stale progress, read again rather than overwriting another tab's changes.
The maximum revision (`9007199254740991`) remains readable but cannot advance.
Progress does not save form contents, create financial records or change the
snapshot. It is not available in the demo or through MCP.

## Snapshot

### `GET /api/changes?since=<cursor>`

Use the opaque `X-Monori-Cursor` response header from a snapshot. This
bearer-authenticated long poll returns `{cursor, refresh}` immediately on
invalidation or after 20 seconds of inactivity. Repeat with the returned
cursor. `refresh: true` means fetch a new snapshot. An optional `X-Monori-Tab`
header shared by writes and polls suppresses up to 32 consecutive same-tab echoes.
Mixed-source changes or a server restart cause a conservative refresh.

This targets a **single API worker**. Notifications are in memory, scoped to
the authenticated user, and triggered by successful financial REST and MCP
writes, admin deletions and manual background sync completion. Each user may
hold 16 concurrent waits; excess waits receive HTTP 429.
Scheduled jobs and direct database edits do not publish notifications.
Do not distribute polls across independent workers; their cursors differ.

### `GET /api/snapshot`

By default returns the full financial snapshot (abbreviated example below).
`light=1` limits transactions to the newest rows (`limit` 1–5000); only light
requests with exact `Accept: application/vnd.monori.snapshot` select the binary
frame. Budget can instead open from `/api/budgets/view` without ledger rows.

```json
{
  "accounts": [
    { "id": 1, "name": "T-Bank", "type": "card", "icon": "wallet",
      "color": "#5b6472", "iconImage": null, "currency": "RUB", "sort": 1,
      "archived": false, "openingBalance": 0, "openingDate": null }
  ],
  "groups": [{ "id": 1, "name": "Bills", "sort": 1, "kind": "expense" }],
  "categories": [
    { "id": 1, "groupId": 1, "name": "Rent", "keywords": "rent|landlord",
      "sort": 1, "archived": false }
  ],
  "transactions": [
    { "id": 1, "date": "2026-01-05T00:00:00", "amount": -150000,
      "description": "LANDLORD", "bankCategory": "Housing", "mcc": "6513",
      "categoryId": 1, "accountId": 1, "transferId": null, "comment": "",
      "source": "import" }
  ],
  "budgets": [{ "categoryId": 1, "year": 2026, "month": 1, "amount": 150000 }],
  "transfers": [],
  "transactionsTotal": 1
}
```

Query parameters:

| Param | Meaning |
| ------- | --------- |
| `light` | `1` caps `transactions` at the newest `limit` rows, still in canonical `date, id` order. Everything else — accounts, groups, categories, budgets, connections — stays complete. |
| `limit` | Size of that window: 1–5000, default 500. Validated whenever it is present, but only has an effect together with `light`. |

`transactionsTotal` counts all visible transactions, excluding hidden rows, so a client can
tell how much of the ledger it holds. The ledger path can request `?light=1` for a
fast first paint and then fills the rest in the background over
`GET /api/transactions` with `limit`/`offset`, merging each chunk into the
canonical order.

## Accounts

Where transactions live: cards, cash, savings. `type` is one of `card`, `cash`,
`savings`, `other`. Set `currency` at creation (default `RUB`); it is immutable.
For [balances](accounts.md#balances) count accepted movements, not every row.
`offBudget` defaults to false and changes participation for all history. A patch
that would separate a linked refund from its purchase returns `409`.
**Account deletion also removes schedules and their occurrence/reminder history**;
`reassignTo` moves transactions, not schedules.

| Method | Path | Body | Notes |
| -------- | ------ | ------ | ------- |
| GET | `/api/accounts` | — | List, ordered by `sort`. |
| POST | `/api/accounts` | `{name, type?, offBudget?, icon?, color?, iconImage?, currency?, openingBalance?, openingDate?}` | `409` duplicate name, `400` bad type/color/image. `color` is `#rrggbb`; `iconImage` is an image data URL (size-capped) that overrides the glyph. |
| PATCH | `/api/accounts/{id}` | `{name?, type?, offBudget?, icon?, color?, iconImage?, currency?, openingBalance?, openingDate?, archived?}` | Omit `currency`, send `null` or repeat the exact stored label, including legacy values. A different label rejects the entire update with `409`. `iconImage: ""` clears the custom image back to the glyph. |
| DELETE | `/api/accounts/{id}` | — | Query `?reassignTo=<id>` moves its transactions first. A non-empty account without a target, or the last account, gives `400`. |
| POST | `/api/accounts/reorder` | `{ids: [...]}` | Must list every account exactly once. |
| POST | `/api/accounts/{id}/reconcile` | `{actualBalance}` | Posts an `adjustment` transaction for `actualBalance − computed balance`. Records a receipt even for an exact match. Returns `{delta}`. |
| GET | `/api/accounts/{id}/reconciles` | — | Latest 50 receipts, newest first: `id`, `createdAt` (UTC), `actualBalance`, `computedBalance`, `delta`, nullable `adjustmentTxId`. Amounts in integer kopecks. |

## Retrying financial creates

`POST /api/transactions` and `POST /api/transfers` accept one optional
`Idempotency-Key` header, for example `Idempotency-Key: b1234567-0000-4000-8000-0123456789ab`.
Generate a fresh UUID per intended create. If the response is lost, retry the same
endpoint and body as the same user with the original key, **not** a fresh key.
Without this header each successful POST creates a new entry. MCP tools do not forward this header.

- A matching retry returns HTTP 200 with the original `{"id": 123}` or
  `{"transfer_id": "…"}`, even after edits or deletion. Concurrent retries create
  only one transaction or one transfer with two legs. Failed writes consume no key.
- Keys are per user across both endpoints. A different endpoint or different
  validated fields under a committed key return `409` (`idempotency key already used for a different request`).
  JSON field order, accepted aliases and spelling out defaults do not matter.
  Normal schema validation still applies. Never automatically resubmit a conflict
  with a new key: first reconcile the original create.
- Use a hyphenated UUID, case-insensitive. Malformed or repeated headers return
  `422` (`invalid idempotency key`). [Receipts](data-model.md#financial_create_receipts)
  do not expire. Older servers ignore the header; upgrade all writers before relying on retries.

## Transfers

A transfer is an entity over two transactions — a negative leg on the source
account, a positive leg on the destination — that both carry its `transferId`.
The transactions themselves stay ordinary rows with their own ids and dedup
hashes for re-sync matching. Both legs
are uncategorized while merged, so transfers never count as income or expense.

| Method | Path | Body | Notes |
| -------- | ------ | ------ | ------- |
| GET | `/api/transfers` | — | `{rows: [{id, outTxId, inTxId, origin, note, createdAt}]}`. `origin` is `manual` (created here or by the dialog) or `matched` (found by detection). |
| POST | `/api/transfers` | `{fromAccountId, toAccountId, amount, date, comment?}` | Creates both legs and merges them. `amount` must be positive; the two accounts must differ. Returns `{transfer_id}`. [Retry contract](#retrying-financial-creates). |
| POST | `/api/transfers/from-transaction/{transactionId}` | `{accountId}` | Creates the opposite leg on another owned account and links it to the existing transaction atomically, preserving its ID and import hash. Returns `{transfer_id}`. `404` for an unknown or unowned transaction; `400` for an invalid account, zero amount, adjustment, split, existing transfer or refund link. |
| POST | `/api/transfers/link` | `{outTxId, inTxId, note?, originalAccounts?, accountNames?, fromAccountId?, toAccountId?}` | Merges a pair already in the ledger. Account moves require the original pair of account IDs and the two final account names, both in outflow/inflow order. Stale reviews are rejected. `400` unless the legs are one outflow and one inflow on two different accounts, neither already in a transfer. The amounts need not match — the caller is the user, who knows about fees. Returns `{transferId}`. |
| DELETE | `/api/transfers/{transferId}` | — | **Splits** the transfer: both transactions stay and get their pre-merge categories back. Deleting the money means deleting the two rows afterwards. `404` if unknown. |
| GET | `/api/transfers/suggestions` | `?maxDays=5&reviewAccounts=true` | Opt into review-only same-account pairs with `reviewAccounts` (default false). Pairs detection found but would not merge unasked: `{rows: [{outTxId, inTxId, amount, days, hint}], transactions: [...]}`. |
| POST | `/api/transfers/suggestions/dismiss` | `{outTxId, inTxId}` | Remembers that this pair is not a transfer, so it is never offered again. |
| POST | `/api/transfers/detect` | `?maxDays=5` | Scans the ledger, merges the unambiguous pairs and counts the rest. Returns `{merged: [...], suggested}`. Also called by statement commit. |

### How a pair is detected

A candidate is an outflow and an inflow that sit on two different accounts of
the same user, have **exactly** opposite amounts, fall within `maxDays` of each
other, are both unattached, and have not been dismissed. Candidates are matched
greedily closest-first, and each transaction is used at most once, so the result
does not depend on row order. Automatic merging requires at most one day and no description
mismatch: if only one description hints at a transfer and the other is nonblank,
review is required. Splits, adjustments and refund-linked rows are ineligible. Unequal amounts (a transfer fee) never
match automatically — link those by hand.

## Groups

`kind` is `"income"`, `"expense"` or `"goal"`.

| Method | Path | Body | Notes |
| -------- | ------ | ------ | ------- |
| GET | `/api/groups` | — | List, ordered by `sort`. |
| POST | `/api/groups` | `{name, kind}` | `409` on duplicate name, `400` on bad kind. |
| PATCH | `/api/groups/{id}` | `{name?, kind?}` | `404` if missing, `409` on name clash. |
| DELETE | `/api/groups/{id}` | — | `409` if the group still has categories. |
| POST | `/api/groups/reorder` | `{ids: [...]}` | `ids` must list every group exactly once. |

## Categories

`keywords` is a pipe-separated string (`"coffee|cafe|espresso"`) used by the
importer.

| Method | Path | Body | Notes |
| -------- | ------ | ------ | ------- |
| POST | `/api/categories` | `{name, groupId, keywords?, goalTarget?, goalTargetDate?}` | `400` unknown group, `409` duplicate name. |
| POST | `/api/categories/{id}/keyword-history` | `{token?, overwrite?, includeConflicts?}` | Omit token to preview counts (`uncategorized`, `other`, `current`). Send the returned token to update uncategorized matches; `overwrite: true` also replaces other assignments. `conflicts` lists matching transactions (`id`, `description`, `categoryId`, `categories` with the other matching names). These rows count toward totals but require `includeConflicts: true` in addition to the assignment policy. Returns pre-update counts. Stale preview: `409`. |
| PATCH | `/api/categories/{id}` | `{name?, groupId?, keywords?, archived?, goalTarget?, goalTargetDate?, goalStatus?}` | Partial update. |
| DELETE | `/api/categories/{id}` | — | Leaves its transactions uncategorized; budgets cascade-delete. To move them somewhere instead, use `/merge`. |
| POST | `/api/categories/reorder` | `{ids: [...]}` | Must list every category exactly once. |
| POST | `/api/categories/{id}/merge` | `{into: <id>}` | Moves transactions to the target, unions keywords, sums budgets month by month, deletes the source. `400` when the two sit in groups of a different kind. |

## Transaction rules

All paths below are relative to `/api/rules`. See [Transaction rules](https://github.com/alchemmist/monori/blob/main/docs/rules.md)
for tree limits and semantics. Account deletion and category deletion or merge
return `409` while a rule still references the source, including paused rules.

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/api/rules` (base) | Ordered `{version: 1, revision, rules}` for the signed-in user. |
| PUT | `/api/rules` (base) | Replace the document at its current revision. Stale revision: `409`; invalid targets or tree: `422`. |
| GET | `/context` | Accounts, groups and categories for editing. |
| GET | `/summary` | Coverage, pending rows, match and conflict counts, recurring gaps. |
| POST | `/convert` | `{revision, entries: [[categoryId, words], ...]}`; stale snapshot: `409`. |
| POST | `/preview` | Body: rule document. Returns `{token, rows}`; `?pending=true` returns only actionable rows with the same token. `tx` includes `amount`, `currency`, `account_id` and `category_id`. |
| POST | `/apply` | `{token, ids?}` for saved rules. Omitted IDs select all pending rows; `[]` selects none. Duplicate IDs: `422`. Stale state or unavailable selection: `409`. |
| GET | `/activity` | Latest 50 rule events, newest first. |
| POST | `/activity/{id}/undo` | Undo the latest run only if the ledger and rule state still match; otherwise `409`. |

## Transactions

### `GET /api/transactions`

Query parameters (all optional):

| Param | Meaning |
| ------- | --------- |
| `from`, `to` | Inclusive date bounds; compared at day granularity, so `to=2026-01-31` includes that day's timestamps. |
| `categoryId` | Restrict to one category. |
| `accountId` | Restrict to one account. |
| `uncategorized` | `true` returns only rows with no category (overrides `categoryId`). |
| `q` | Case-insensitive substring match on the description. |
| `limit` | 1–5000, default 100. |
| `offset` | Default 0. |

Returns `{"total": <count>, "rows": [ ...serialized transactions... ]}`, ordered
newest-first (`date DESC, id DESC`).

### Mutations

| Method | Path | Body | Notes |
| -------- | ------ | ------ | ------- |
| POST | `/api/transactions` | `{date, amount, accountId, description?, bankCategory?, mcc?, categoryId?, comment?}` | Creates with `source: "manual"`; returns `{id}`. [Retry contract](#retrying-financial-creates). Hash computed server-side. `accountId` is required and must exist. `categoryId` of `0`/`null` means uncategorized; a non-existent id gives `400`. |
| PATCH | `/api/transactions/{id}` | any subset of the create fields (`accountId` moves the row to another account) | Recomputes the row hash from account/date/amount/description; preserves original import identity. |
| DELETE | `/api/transactions/{id}` | — | `404` if missing. |
| POST | `/api/transactions/bulk` | `{action, ids, categoryId?}` | `action` is `categorize`, `move`, or `delete`. Returns `{affected}`. |
| GET | `/api/transactions/{id}/refund-suggestions` | — | Suggests eligible purchases for a positive transaction. Pass `source_uid` for an incoming split part. `?include_all=true` returns all eligible purchases for manual selection, without requiring a merchant or exact-amount match. |
| PUT | `/api/transactions/{id}/refund` | `{originalId, partUid?, sourceUid?, sourceAmount?}` | Supply `sourceUid` and `sourceAmount` together to extract a saved incoming part into a new credit. `partUid` identifies a purchase part. Links a refund to its purchase and copies the purchase category. Several partial refunds may share a purchase, but their sum cannot exceed it. |
| DELETE | `/api/transactions/{id}/refund` | — | Removes the link and clears the inherited category. |

`categorize` and `move` are equivalent — both set `categoryId` on every id.

## Budgets

A budget cell is `{categoryId, year, month, amount}`. Setting `amount` to `0`
deletes the cell.

| Method | Path | Body | Returns |
| -------- | ------ | ------ | --------- |
| PUT | `/api/budgets` | one cell | `{ok: true}` |
| POST | `/api/budgets/bulk` | `{cells: [...]}` | `{set: <count>}` |
| POST | `/api/budgets/copy` | `{fromYear, toYear, fromMonth?, toMonth?}` | `{copied: <count>}` |

`copy` works in two modes: give **both** `fromMonth` and `toMonth` to copy a
single month, or **neither** to copy a whole year. The destination scope is
cleared first, so it becomes an exact copy of the source (anything else is a
`400`).

## Recurring payments

Requires `MONORI_RECURRING=1` (otherwise 409). Under `/api/recurring`:

- `POST` creates a schedule. Send `accountId`, nonzero signed `amount`,
  `startDate` (ISO date) and `frequency` (daily, weekly, monthly or yearly).
  Optional: `interval` (1–366, default 1), `categoryId` matching the sign,
  `payee`, `description`, inclusive `endDate` and `autoCreate` (default true).
- `GET` lists without advancing. `POST /process` writes through today's date in
  the user's time zone. Both return `rows`, `createdTransactionIds`, `dueReminders`
  and `materializationTruncated`. Only processing creates occurrences: repeat
  while truncated (200 per batch). Monthly and yearly advancement preserves
  the original day where possible and an original month-end across short months.
- With `autoCreate: false`, an occurrence saves a reminder snapshot instead of
  a transaction. `DELETE /{id}/reminders/{dueDate}` clears its pending flag.
- `PUT /{id}` replaces schedule fields without replaying processed dates. A
  changed start must follow the last occurrence. `DELETE /{id}` removes the
  schedule but keeps created transactions.

The web client uses `api.recurring()` for reads. Each `api.processRecurring()`
call processes one batch; the caller decides when to continue. Supply all editable
fields to `createRecurring` and `updateRecurring`, including explicit defaults
and nullable fields. Use the reminder's `snapshot` for historical details, not
its current schedule. `acknowledgeReminder` takes the schedule ID and due date.

## Import

> The import row objects use snake_case `bank_category` (not `bankCategory`),
> unlike the rest of the API — they mirror the parsed statement shape.

### `POST /api/import/preview`

Body `{text}` — the raw statement paste. Parses it, auto-categorizes each row,
and flags rows already covered by the database as duplicates.

```json
{
  "rows": [
    { "date": "2026-01-05T12:30:00", "amount": -45000, "currency": "RUB", "description": "COFFEE",
      "bank_category": "Cafes", "mcc": "5814", "hash": "…",
      "accountId": 1, "categoryId": 3, "predictedCategoryId": 3, "comment": "", "duplicate": false }
  ],
  "errors": [{ "line": 7, "error": "unparseable date or amount", "raw": "…" }]
}
```

### `POST /api/import/duplicates`

Send `{rows}` after changing accounts. Both `duplicates` and `predictions`
(`{categoryId, comment}`) are indexed in input order. Preserve manual choices.

### `POST /api/import/commit`

Send `{rows, accountId?}` with the reviewed preview rows including `currency`. The optional batch
account overrides the individual destinations. Keep `predictedCategoryId` and
`comment` on automatic rows. Set `categoryManual: true` for explicit choices,
including `categoryId: null`. Direct rows without prediction metadata are manual.
Stale automatic predictions or a preview flag (`duplicate`) without the reviewed
`comment` return `409` before any insert. Reopen older review sessions from the
original file, not just the previously unflagged rows. Invalid destinations
or currencies return `400`. The server recomputes each hash (never
trusting the client) and skips only as many occurrences of a hash as the database
already holds, inserting the rest with `source: "import"`.
Each destination with new rows gets a separate [statement batch](importing.md#statement-batches).
The response counts cover all destinations, including skipped-only accounts.

```json
{ "inserted": 42, "skipped": 3, "transfersMerged": 1, "transfersSuggested": 2 }
```

The commit also runs transfer detection over the ledger, subject to the
[matching rules](#how-a-pair-is-detected); `transfersMerged` counts
what it linked and `transfersSuggested` what it left for the user to confirm.

Committing the same batch twice inserts nothing the second time — the operation
is idempotent. See [Importing statements](importing.md) for the dedup rules.

## Connections

A connection is **one bank login owned by the user**; any number of accounts
link to it (`PATCH /api/accounts/{id}` with `{connectionId, bankRef}` — pass
`connectionId: 0` to unlink). By default a sync pulls each linked account in turn.
T-Bank manual requests can instead select one linked account. FNS uses a separate receipt login without linked bank accounts. Bank credentials and sessions
use `MONORI_ENCRYPTION_KEY` or the auto-generated key. Connections also appear in
the snapshot as `connections[]`, never carrying any secret material. See
[Configuration → Bank sync connectors](configuration.md#bank-sync-connectors).

### `GET /api/connections/available`

The connectors offered in the bank picker, each with its declared form fields:

```json
[{ "bank": "tbank", "kind": "playwright", "label": "T-Bank (browser sync)",
   "connectionParams": [{ "name": "phone", "label": "Phone", "secret": false, "required": true },
                        { "name": "password", "label": "Password", "secret": true, "required": true }],
   "accountParams": [{ "name": "account", "label": "T-Bank account number", "required": true }] }]
```

`connectionParams` describe the per-login credentials; `accountParams` describe
the per-account locator stored as the account's `bankRef`.

With manual periods and a compatible pilot enabled, `manualPeriods` adds a
bank-local calendar to that connector. It contains `timezone`, `today`, the
inclusive start date for each finite preset (keyed by preset name), and
`last_month_end`. All other presets end today. The picker sends the displayed
bounds as a custom range so that crossing midnight does not shift them.
Without this field the UI sends only bodyless sync requests. Standard sync
remains the default and does not imply verified incremental coverage.

An optional `archiveSync: true` alongside `manualPeriods` enables **All
available history** on first and repeat sync. This advertises the ability to
request an archive, not proof of its coverage. The dialog submits the intent
without dates or a preview. Deploy the updated web client before enabling
`MONORI_SYNC_ARCHIVE` because older clients validate connector fields strictly.

When the verified refresh pilot is also enabled, `verifiedRefresh: true`
allows existing connections to preview incremental refresh or the next gap.
This flag indicates API support, not a verified baseline for a given account.
The dialog requires a successful preview before offering **Sync now** for
these modes. Changing the period or saving a bank account clears the preview.
First-time linking does not offer incremental refresh or gap planning.
Deploy the updated client before enabling this flag on the API.

### `POST /api/connections`

Body `{bank, kind, credentials: {…}}` — the credential keys are the connector's
declared `connectionParams`; missing required fields answer `400`. Creates a
connection in the `disconnected` state and returns it (without secrets). Link
accounts to it afterwards via `PATCH /api/accounts/{id}`.

### `PATCH /api/connections/{id}`

Body `{credentials: {…}}` — replaces the stored credentials and clears the
cached session.

### `DELETE /api/connections/{id}`

Removes the connection and unlinks its accounts (they stay, as manual
accounts). Returns `{deleted: id}`.

### Private sync worker protocol (not a public endpoint)

Deploy the worker before enabling period requests. Public no-body sync still
uses the legacy protocol. A scoped runner checks `GET /v2/capabilities` for
`{"protocol":2}` and uses only `POST /v2/runs/{cid}`. An old or incompatible
worker must fail, never silently interpret the request as an unbounded pull.

The private start body adds `scope` (user ID, linked account ID, attempt UUID
and resolved plan) to the bank, kind, credentials, session and account reference.
`since` must be null. A single supported window is required. The worker keeps
the plan on the original connector through account, CAPTCHA, code and PIN
questions. `POST /v2/runs/{cid}/sms` accepts only `code` and the current `key`
(attempt and challenge UUIDs). A replaced or consumed key returns 409. This is
not a substitute for checking ownership in the public router.

`done` carries a batch, not a guarantee of completeness. Check its evidence.
The initial transport accepts at most 10,000 rows and 8 MiB of serialized batch
data; exceeding either returns an empty **partial** batch without coverage.
`POST /v2/runs/{cid}/discard` accepts the challenge key itself and discards
only a matching parked question. Cleanup is best effort. Never fall back to
connection-wide cancellation if an older worker lacks this endpoint.

The application must not expose private sessions, checkpoints or worker payloads.

#### Closed-window stream extension (private v3)

Before sending a stream, the remote runner additionally checks
`GET /v3/capabilities` for `{"protocol":3}`. The typed start and challenge
routes remain v2. A stream scope adds a fresh `stream_id` and `following`,
the ordered remaining attempt IDs and date windows. The worker verifies that
windows are finite, contiguous, newest first and within the adapter limit.
Only explicit presets and custom dates are supported, with at most 32
windows across all sources. Neither real pilot currently opts in.

- A `batch` response is bound to the stream and attempt. The worker keeps one
  outstanding result. A partial, oversized or unclosed stream window fails
  without a receipt; earlier commits remain intact.
- After commit, `POST /v3/runs/{cid}/next` sends `{stream_id, attempt_id}`
  for the previous batch. It cannot change dates or the source. Repeating
  the last ACK replays its outstanding successor without reading another
  window. Stale or concurrent ACKs return `409`.
- `POST /v3/runs/{cid}/close` with `{stream_id, final_attempt}` releases the
  final committed batch. Omitting `final_attempt` aborts only that generation.
  Cleanup is best effort. A worker restart loses the live feed, not receipts:
  resume starts a fresh generation at the first uncommitted window.

These are internal worker requests, not browser APIs. No arbitrary page
fragments, bank cursors or challenge answers are persisted by this extension.

### `POST /api/connections/{id}/sync`

Without a body, runs a sync now over every linked account (`400` if none are linked). If login
needs user input the response includes a typed `challenge` and the connection
moves to `awaiting_sms`; otherwise each account's rows are committed as their
own batch (`source: "sync"`) and the response summarizes the run:

```json
{
  "status": "awaiting_sms",
  "message": "A confirmation code was sent to your phone.",
  "challenge": {
    "kind": "code",
    "prompt": "Enter the 4-digit code sent by Yandex Pay.",
    "codeLength": 4,
    "imageUrl": null,
    "accounts": [],
    "canResend": false
  }
}
```

Yandex Pay reads dates without a year as current Moscow year dates without
prompting. The `year` challenge remains supported for older workers only.

The standard challenges (`code`, `pin`, `captcha`, `account`) use the same
`awaiting_sms` status. Read `challenge.kind` to choose the UI. For `pin`, show the bank
prompt and a masked numeric field without resend controls. For `account`, display the
`accounts` labels in order and submit the selected one-based index as a string
through the same `/sms` endpoint. CAPTCHA challenges carry `imageUrl`,
while code challenges may declare `codeLength` and whether the UI may offer a
resend action through `canResend`.

For a recognized Yandex Pay PIN entry or creation challenge, the optional
`remember:` prefix on the four-digit answer requests encrypted retention
with this connection's session after Pay card history is visible. Without it
the PIN is transient. Never prefix SMS, CAPTCHA or confirmation answers.
Older workers reject prefixed answers; upgrade the worker before opting in.

```json
{ "status": "connected", "inserted": 12, "skipped": 3,
  "accounts": [{ "accountId": 1, "inserted": 8, "skipped": 2, "batchId": 8,
                 "dateFrom": "2026-02-01T09:00:00", "dateTo": "2026-02-14T18:20:00" }],
  "dateFrom": "2026-02-01T09:00:00", "dateTo": "2026-02-14T18:20:00" }
```

#### Manual period pilot

Omit the body for legacy behavior. FNS accepts a finite foreground period
without an `accountId` or a feature flag. Other period-aware connectors require
`MONORI_MANUAL_PERIODS=1` on the API. Send one explicit finite selection:

```json
{ "period": { "kind": "preset", "value": "last_7_days" } }
```

```json
{ "period": { "kind": "custom", "start": "2024-02-29", "end": "2024-03-01" } }
```

For T-Bank, include a positive integer `accountId` **beside** `period` on
`/sync` and `/sync/preview` to limit the export and import to that local account.
The server resolves its bank reference within the authenticated connection;
card tails cannot redirect these rows. An unlinked ID returns `404`. The choice
is frozen through challenges, retries and resume. Do not send it with `/sms`.
Omitting `accountId` preserves connection-wide behavior and card routing.

Allowed presets: `last_7_days`, `last_30_days`, `this_month`, `last_month`,
`last_3_months` (this month to date and the previous two), and `this_year`.
The server fixes both inclusive dates in the source timezone at start. Invalid,
future, reversed or oversized windows, extra fields, explicit `null` and
unsupported open-history requests return `422`. Disabled or incompatible connectors
return `409`. No real bank is enabled by the flag alone.

With `MONORI_SYNC_WINDOWS=1`, a range connector declaring both a finite
window limit and window resume can split a longer custom period or preset.
The API freezes disjoint, inclusive windows in chronological order per source,
with at most 32 deliveries across all sources for a split request. The preview
still shows the full requested range. Each delivery uses a separate v2 request
and attempt ID. The next request waits for the previous receipt to commit.
This is not a streaming cursor protocol. Incremental refresh and `next_gap`
keep their existing limits. No feed is divided into arbitrary pages.

For a retryable manual sync, send one `Idempotency-Key` header containing a
random UUIDv4. Repeat the same `/sync` body and key after a lost response.
The key is scoped to the signed-in user and connection. A new key or no key
requests a fresh read. Bodyless sync does not use this header.

For FNS, the key preserves the selected dates, not the result or a pending
sign-in question. A retry can read receipts again or restart sign-in. Keep one
login at a time per connection: `/sms` answers the current FNS challenge.

For account-based manual syncs:

- A completed request returns its original summary, including partial outcomes,
  without reading the bank again. Use a fresh key to recheck a partial period.
- While waiting for input, a retry returns the current live question. During an
  active pull it returns `409` rather than launching a second worker.
- After interruption, a retry skips committed accounts, keeps the original
  dates and reopens the first unfinished account. Login may be required again.
- Invalid keys return `422`. A different selection, changed source or card
  mapping, or removed import batch prevents replay (`409`).

A completed account-based request adds `periods` to the normal summary, for example:

```json
{
  "periods": [
    {
      "accountId": 7,
      "requested": { "start": "2024-02-29", "end": "2024-03-01" },
      "outcome": "partial"
    },
    {
      "accountId": 8,
      "requested": { "start": "2024-02-29", "end": "2024-03-01" },
      "outcome": "empty"
    }
  ]
}
```

For split requests, `periods` contains one outcome per delivered window;
`accounts` contains destination batch summaries. Account IDs may repeat.
Check every source outcome: `complete`, verified `empty`, or `partial`.
`connected` describes authentication, not completeness. Partial results may
include in-range imports. `dateFrom` and `dateTo` describe rows, not coverage.
The manual batch is tagged `manual_period` while transactions retain source
`sync`; it neither advances `lastSync` nor establishes a legacy incremental baseline.

#### Scheduled incremental refresh (offline pilot)

`/api/connections/{cid}/sync/schedule` is owner-only. No connection is
scheduled by default. See `MONORI_SYNC_SCHEDULES` in configuration.

For eligible adapters, `/api/connections/available` includes `scheduleSync`.
`true` allows a linked connection to request a schedule; it does not certify
its baseline or session. `false` lets owners inspect and remove existing
schedules while the operator has paused scheduling. The field is absent for
unsupported adapters. Deploy the strict-schema web client before registering
an eligible adapter. The dialog displays the next run in the device timezone,
not the bank calendar zone. It never schedules a run just by selecting an
interval. After a lost response, reopen the dialog to check the stored state
or remove the schedule explicitly.

- `GET` returns `null` or `{hours, timezone, enabled, nextAt, outcome}`.
  `nextAt` is UTC, or `null` while inactive. `timezone` is the bank calendar
  zone. Intervals count elapsed hours, even across daylight-saving changes.
- `PUT` with `{"hours": 6}` opts in or replaces a schedule. Allowed intervals
  are 6, 12 and 24 hours. The first run waits a full interval. This requires
  an idle, connected source with a cached session, a verified incremental
  baseline for every linked bank account and explicit adapter support.
  FNS uses a separate receipt path with a connected cached session instead
  of a bank baseline. Neither T-Bank nor Yandex Pay qualifies. Changing accounts or card routing requires new
  consent. Enabling does not contact the bank.
- `DELETE` returns `204` and revokes future runs even when the operator flag
  is off on the connection-owning API. Read-only connection routes reject writes.
  It does not undo committed rows or cancel an in-flight run; use the
  existing run-specific cancel endpoint for that.

The API polls once per minute and starts at most one scheduled pull at a
time across workers. An active manual lease blocks the same connection.
The scheduler sends a cached session and **no login credentials**. The
persisted slot UUID is the incremental request key. Missed intervals coalesce.
Only `completed` starts a fresh interval, measured from completion. `scheduled` and
`running` indicate a pending or active slot. `confirmation_required`, `partial`,
`failed` and `interrupted` suspend scheduling. Check progress to continue a
live question or run a manual refresh, then opt in again. Disabling the
operator flag suspends polling but does not erase consent. Keep a single
API worker when using legacy sync.

`retry_wait` means the same scheduled read can safely be retried. The schedule
reports `nextAt` in UTC while enabled. The API waits at least 5, 10 and 20
minutes respectively, or the provider's longer minimum, plus random jitter of
up to 25% of the base delay. After three retries the schedule stops. The slot,
run ID, snapshot and committed receipts survive restarts. Explicit resume of
the pending slot returns `409`; deleting the schedule cancels future attempts.
Only an adapter-classified temporary read failure qualifies, not a transport
timeout, login challenge, partial result or uncertain session change. Deploy
the updated strict-schema client before enabling scheduled retries.

#### Verified archive pilot

With `MONORI_MANUAL_PERIODS=1` and `MONORI_SYNC_ARCHIVE=1`, an adapter that
explicitly supports a verified archive boundary can accept:

```json
{ "period": { "kind": "all_available" } }
```

This is not a preset or the default. Neither T-Bank nor Yandex Pay currently
supports it. Disabled archive mode, missing boundary capability, client-provided
dates and `/sync/preview` for this intent return `422`. The end is fixed at
the bank-local snapshot day before login. Each authenticated account must
supply its own inclusive archive start and terminal evidence in one bounded
batch. `periods[].requested` reports the resolved finite interval, not the
oldest transaction date or a claim about when the account opened.

A missing boundary, retention limit or oversized batch fails that source
(`502` for synchronous calls) without saving its transactions or advancing
coverage. Earlier committed sources survive. Retry or resume reuses the
frozen snapshot and checks the original archive observation before replaying
its receipt. A removed observation prevents replay (`409`). A new request
reads the source again. No open interval is stored as verified coverage.

#### Verified refresh pilot

With `MONORI_VERIFIED_REFRESH=1` and manual periods enabled, `/sync` also accepts:

```json
{ "period": { "kind": "incremental" } }
```

```json
{ "period": { "kind": "next_gap", "start": "2024-03-01", "end": "2024-03-14" } }
```

`incremental` revisits the last three continuously verified days by default
and reads through today. A missing baseline on any linked source stops the
whole request before browser access with `409` and
`{"detail":{"reason":"missing_baseline","accountIds":[7]}}`. Choose an
explicit period ending today first. Only confirmed results qualify. If the
refresh exceeds the connector limit, fill gaps first (`422`).

`next_gap` reads at most the earliest missing window per account inside the
inclusive dates. Covered accounts are skipped. A fully covered horizon returns
`409`. Use a new key for the next gap; reusing the key replays the original
request. A `custom` request always rechecks its full interval with a new key.

### `POST /api/connections/{id}/sync/preview`

Send a manual `/sync` body without an idempotency key. Returns a list of
`{accountId, requested: {start, end} | null}` without writing state or contacting
the bank. `null` means that account has no remaining gap. This is a preview,
not a reservation: the bank day or coverage may change before a fresh `/sync`.
The response to `/sync` reports the dates actually requested.

### Background manual sync

When `MONORI_SYNC_BACKGROUND=1`, eligible manual calendars also advertise
`backgroundSync: true`. Deploy the updated web client before enabling this
flag because older clients validate connector fields strictly. The dialog
uses this mode only for explicit manual periods, never for standard sync.
The dialog checks the latest run on reopening. While showing progress, it
waits one second between reads for `running`, five seconds for `awaiting_user`
and thirty seconds for `retry_wait`. Hidden tabs wait at least fifteen seconds.
Failed reads double the delay up to thirty seconds. A successful read restores
the interval for the reported stage. Polling stops at terminal stages.

If the dialog discovers an existing run while dates are being edited, stopping
or resuming it discards the unsent dates. They do not describe the existing run.

If a progress read after **Stop sync** returns a different run or no run,
the dialog keeps the displayed counters and asks the user to reopen it.
It does not treat the other run as cancelled. Closing the dialog does not
cancel a background question. A standard sign-in still shows **Cancel** and
releases the login on dismissal, even if the connector also supports
background requests. The dialog binds answers and progress actions to the
connection that issued the question or run. A background question without
a challenge identifier is an error, never a request for a legacy answer.

To request background execution, append `?background=true` to a manual
`POST /sync`, `POST /sync/{runId}/resume` or `POST /sms` with `challengeId`
under the connection. The default remains synchronous. A new dispatch returns
`202 Accepted` with a progress snapshot including `runId` after the API has
committed the frozen request and claimed ownership. This is not a completion
receipt. A completed replay or a live question instead returns the usual `200`.
Bodyless starts and legacy answers reject background mode (`422`); a disabled
flag returns `409`. Capacity is four simultaneous background calls per API
process; `503` means no slot was available. There is no waiting queue.

Poll `/sync/progress` and check `runId` before displaying updates. On
`awaiting_user`, resume on the same API process to retrieve the live question,
then submit the answer once. Stop polling on terminal stages. Browser state
and answers are not durable. After process loss, wait for `interrupted` or
cancel, then explicitly resume. Already committed windows remain imported.

### `GET /api/connections/{id}/sync/progress`

Returns the latest manual run for the authenticated owner, or `null` before
any journaled run. Bodyless sync and previews never create runs.

```json
{
  "runId": "128f2105-71ab-41f2-aa21-43612275b240",
  "stage": "awaiting_user",
  "sourceCount": 2,
  "committedSources": 1,
  "inserted": 23,
  "skipped": 4
}
```

Stages are `running`, `awaiting_user`, `interrupted`, `failed`, `cancelled`,
`partial`, `completed` and (scheduled only) `retry_wait`. A missing or expired lease makes a nonterminal run
appear interrupted on read. `committedSources` counts sources with all planned
windows committed. Split requests also return `windows` with `total`,
`committed` and `last` (the latest committed `periods` entry or `null`).
These counters and dates describe delivery, not verified coverage. Partial
windows count as delivered but cannot certify coverage. Independent windows
can still proceed; any partial result keeps the final stage `partial`.
The journal survives API restarts but does not restore a browser, prompt or OTP.

### `POST /api/connections/{id}/sync/{runId}/resume`

No body. Reuses the frozen manual request, even if the original client did not
supply an idempotency key. A new unkeyed `/sync` still starts a fresh read.
Resume validates the owner, connection, source generations, routing, connector
capabilities and committed batches. It skips the committed window prefix, even within a source, and may ask
for a new login. A live question on this API process can be returned again;
an active worker elsewhere returns `409` until cancellation or lease expiry.
A fully delivered request replays its summary without changing the latest run.
Use a new request to recheck a partial window. No automatic retry occurs.

### `POST /api/connections/{id}/sms`

Body `{code}` — answers the current challenge. The response may request another
challenge. Once verification completes, the remaining linked accounts
follow on the now-cached session; returns the same summary as `/sync`. Returns
`409` if no login is awaiting a code.

For a manual period, send `{code, challengeId}` using the latest `challengeId`
from the `awaiting_sms` response. Every new question replaces that identifier.
A live question expires after ten minutes. Never replay a code after a lost
response: repeat the keyed `/sync` request instead. After process loss a stale
answer returns `409`. The dialog reuses a key on Retry where `crypto.randomUUID`
is available, but does not persist it after closing or reloading. A finite manual request holds a database lease per connection. A competing
process receives `409` while the lease is live, including retries with the same
key. Route answers to the original API process. After process loss, wait for
expiry (up to ten minutes since the last renewal) or explicitly cancel before
retrying. The lease renews on a committed source, a new question and a valid
answer. During each manual runner call the API also attempts renewal every
200 seconds, at most six times, using a separate database connection. This
bounds renewal for a hung call, not the lifetime of the browser thread.
Waiting for an answer does not extend the question deadline. Late results
cannot write after expiry. A bodyless sync or legacy answer reserves its
connection for the duration of that HTTP call. Concurrent starts and answers
on the same API process return `409`; a due schedule waits for a later poll.
The reservation ends when the call returns, including when it asks for a code.
It is not a database lease. Keep a single API worker when mixing legacy and
manual requests.

### `POST /api/connections/{id}/cancel`

Abandons a login parked at the OTP step: closes the connector (releasing its
browser session) and drops the connection out of `awaiting_sms`. Called when the
user closes a foreground login mid-verification. Foreground `/sync` and `/sms`
questions carry an `X-Sync-Run-Id` response header. The tab sends that UUID as
`?run_id={runId}` on dismissal. It never falls back to a connection-wide cancel
when the header is missing or invalid. Standard login IDs are process-local
and a new login replaces the previous ID. Manual periods use the journal ID.
Deleting the account awaiting confirmation returns `409` until the user finishes
or cancels sign-in. Collapsing the tab does neither.

For a background sync, use
`?run_id={runId}` on explicit **Stop sync**. This checks the active journal
and lease together; stale or finished runs return `409` without signalling
another run. An unscoped cancel remains connection-wide for older clients.
Cancellation also revokes the manual
lease across processes. This fences further writes, not necessarily the browser
in another process. Already committed source imports are not rolled back.

## Interactive docs

Because the backend is FastAPI, live OpenAPI docs ship with every instance:
Swagger UI at `/api-docs`, ReDoc at `/api-redoc`, and the raw schema at
`/openapi.json`. (The `/docs` path serves this documentation site instead.)
