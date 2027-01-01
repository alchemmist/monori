# Currency registry

The server registry lists RUB, USD, EUR, GBP, CHF, KZT, BYN, GEL, AMD, TRY,
AED, CNY and RSD. Each uses two decimal places: 100 minor units make one
major unit. RUB is the default and the designated conversion pivot. The
registry alone does not convert amounts or change reporting totals.

Lookup trims whitespace and uppercases codes. Unknown historical labels remain
readable by code, while the server registry validator rejects unsupported codes.

`account_currencies` uses an explicit transaction denomination when supplied,
otherwise the account currency. A missing account, user or account owner
raises `LookupError` on lookup. Only existing records can supply a default.

## Dated exchange rates

Rate reads, writes and conversions require a real calendar date in `YYYY-MM-DD`
form. Invalid dates raise `ValueError` before database access, even for an
empty batch or an identity conversion. `to_base` also accepts a validated
transaction timestamp and uses its local calendar day without timezone
conversion. It validates the date even when the amount is zero.

RUB is the permanent pivot, always quoted at 1/1, regardless of the user's
reporting currency. The backend looks up the latest stored quote on or before
the transaction's calendar date, never a later quote. For a supported non-pivot
currency, store the rubles per unit as a pair of positive signed 64-bit integers.
The rate table uses decimal strings for `numerator` and `denominator` in JSON.
A manual override takes precedence over a feed quote for the same currency
and publication day. A later publication still applies from its own date.

`store_rates` reports `submitted` (all entries), `written` (inserts and updates),
`protected` (feed entries skipped to preserve manual quotes) and `invalid`
(unsupported or pivot codes and malformed quotes). Each submission counts
once in exactly one of the last three categories.

`cbr` identifies quotes from the Central Bank of the Russian Federation
(Bank of Russia). Lookups never request quotes from the network. If a
required non-pivot quote is missing, `rate_on` and `convert` raise
`RateUnavailableError`, even when the other conversion leg is available.
The rate table reports the actual publication date and source. It marks
older quotes as stale and omits unavailable currencies. Its default date
is today in UTC.

## Conversion arithmetic

```text
minor units in B = minor units in A × rate(A) ÷ rate(B)
```

The backend passes the amount and both exact quotes to `monori_mfk.convert_minor`.
The kernel rounds only the final result to the nearest minor unit, breaking
ties toward the even integer: 100.5 becomes 100, and −101.5 becomes −102.
An invalid rate raises `ValueError`; signed 64-bit overflow raises `OverflowError`.
Consumers that send amounts as JavaScript numbers must enforce their own
safe-integer bounds.

Same-currency conversion returns the amount unchanged. Valuing zero in the
reporting currency also needs no quote. Other valuations fail if either
quote is missing. These helpers do not fetch rates, change ledger writes
or alter the totals shown in the app.

## Bank of Russia publications

The internal refresh helper requests the daily XML feed for a calendar day.
Feed requests and backfill require `YYYY-MM-DD` dates, not timestamps.
Omitting the date selects today in UTC. Feed requests cap each HTTPX timeout
(connect, read, write and pool) at ten seconds, preserving shorter timeouts
without changing a shared client. This is not a total request deadline.

The parser reads XML bytes using the declared encoding and requires one
well-formed `ValCurs` document. It rejects DTDs and malformed XML before
writing. Only direct `Valute` children supply quotes; comments and nested
entries are ignored. Each quote needs exactly one direct `CharCode`, `Nominal`
and `Value`, each with text only. Currency codes are trimmed and uppercased.
Equivalent duplicates collapse to one quote; conflicting duplicates reject
the entire bulletin.

The parser divides decimal `Value` by `Nominal` without rounding or using
floating point. Both reduced components must be positive signed 64-bit integers.
A malformed quote or a bulletin without any supported non-pivot quote fails
before any write, so a corrected publication can be retried. The published
currencies vary over time; there is no fixed row count.

The feed's `ValCurs Date` determines when the quote applies. A weekend or
holiday request may return an earlier bulletin; refresh stores that publication
date, not the request date. It rejects missing, invalid or future publication
dates before writing. A global manual override for that currency and publication
date wins over both refresh and backfill.

`refresh` returns the `StoreStats` from `store_rates`. In an accepted bulletin,
well-formed unsupported and pivot quotes count as `invalid`. A bulletin whose
supported quotes are all protected by manual overrides still succeeds.

`backfill` checks today and the preceding 30 days by default, newest first.
`missing_days` checks for stored CBR publications, not past requests. A weekend
or holiday returning an older publication and a manual-only day remain retryable.
There is no request cache: a later run can pick up a delayed bulletin. Never
create a quote on the requested date to suppress a retry.

Backfill reuses one HTTP client, closing it only if it created it. It stops
at the first feed failure, then writes the earlier validated bulletins. Call
it before opening a write transaction so network waits do not hold a write
lock. Database errors propagate. The caller owns commit and rollback, including
rollback of partial writes on database failure.

`BackfillResult` reports `attempted` and `successful` requests, aggregate
`StoreStats` in `stats`, and the first `failed_day` and `failure` (`transport`,
`http_status` or `invalid_feed`). Without a failure both fields are `None`;
without gaps both counts are zero. No scheduler or API invokes these helpers.

The offline `CBR_FEED` fixture in `server/tests/unit/test_rates_cbr.py` uses
nominals and values from the [Bank of Russia publication for
2025-07-01](https://www.cbr.ru/scripts/XML_daily.asp?date_req=01/07/2025).
To reproduce a quote, remove the decimal separator from `Value` and divide
that integer by `Nominal × 10^fractional_digits`, then reduce the fraction.
For USD, `78,5284` for one unit gives 785284/10000 = 196321/2500 RUB.
For AMD, `20,4251` for 100 units gives 204251/(100 × 10000) = 204251/1000000
RUB per AMD. Tests use the fixture only; it never supplies missing quotes.

## Account picker

`GET /api/currencies` returns the ordered catalog as a JSON array. It is public
so clients can use the same static metadata before signing in. Each entry
has `code`, `name`, `symbol`, `minorUnits` and a boolean `accountPicker`.
The picker offers the twelve entries with `accountPicker: true` in server order.
CHF is in the catalog but not offered for new accounts. The account editor only offers a picker on creation;
existing accounts display their stored code read-only. **Budget and analytics
require a single currency**, including tracking accounts and accounts with zero
opening balance. The snapshot kernel rejects mixed codes (`currency_mismatch`).

While loading or if the request fails, the picker shows the current code
(RUB for a new account) and is disabled. A failure is shown in the form; reopening it
retries the request.

## Read-only legacy currency inventory

Before planning any history changes, take a consistent, access-controlled copy
of the ledger. Both `transactions.currency` (schema 0038 onward) and
`accounts.currency` must exist. The inventory scans the entire copy, including
hidden rows, transfer legs and archived accounts with activity.

Run from the repository root with `uv`, Python 3.12 or later and the
[finance kernel toolchain](development.md#finance-kernel-toolchain). The
`runtime` group installs the backend package, including the currency registry,
and the PostgreSQL driver into the project environment.

Set exactly one target: `MONORI_DB` for an existing SQLite file, or
`MONORI_DATABASE_URL` from a secret for PostgreSQL (use a read-only role with
access to all relevant rows and verify the server certificate). Unset the other.

```sh
uv run --locked --group runtime python scripts/legacy_currency_inventory.py
```

The command opens SQLite in read-only mode. On PostgreSQL it streams grouped
results through the `currency_inventory` server-side cursor in a read-only
transaction. It prints one JSON object. Both `pairs` and `resolution` count
each transaction once, so each map should sum to `transactions`. Omitted counts
are zero. Keys in `pairs` describe stored labels as `transaction/current_account`.

- `missing` means SQL NULL, `blank` means empty or whitespace only, and
  `no_account` means there is no matching account row.
- `rub` is exactly `RUB`. `foreign` is an exact match for another registry
  code (including CHF). `noncanonical` matches the registry only after trimming
  or changing case. `unknown` is any other label. Raw labels are not printed.
- `conflicts` is a subset of `pairs`, not additional rows. It counts different
  nonblank literal labels, even if they differ only in case or whitespace.
  For example, USD on a CHF account counts in `foreign/foreign` in both maps.

The `resolution` counts show which currency source applies to legacy rows:

- `explicit/<label>` preserves every nonblank transaction label, even if it is
  unknown or disagrees with the account. A USD transaction on a RUB account
  stays `explicit/foreign` and also appears in `conflicts`.
- `inferred/<label>` uses the linked financial account (`transactions.account_id`)
  only for a NULL, empty or whitespace-only transaction currency. A blank row
  on a USD account is `inferred/foreign`. Recognized but noncanonical account
  labels stay separate as `inferred/noncanonical`.
- `unresolved` means the transaction currency is missing or blank and the
  account is absent or its currency is missing, blank or unknown. Neither the
  original import account, RUB nor the user's reporting currency is a fallback.

To verify the command without a ledger copy, see the
[operator tests and disposable PostgreSQL runner](development.md#test).
On failure, check the target, read permissions and schema before retrying.
Both inventory modes and the valuation preflight reject non-text labels
other than NULL. Even an empty SQLite BLOB aborts the scan with exit 2 and
no partial report.
Keep the counts private and review discrepancies separately. Inference uses
current account metadata. If an account changed currency, an older transaction
with a blank label may have used a different currency. Inferred counts alone
do not authorize automatic backfill. This report does not rewrite, price or
migrate rows, and a successful run is not an activation check.

### Exact statement identity inventory

On a copy at schema 0045 or later, use the same connection setup to check
whether a [statement key](importing.md#deduplication) covers more than one
currency. This option replaces the label report. It sorts occurrences by
account and stored fingerprint on the database and prints only counts.
Allow database space for the sort. The command keeps only the known codes
for one key at a time.

```sh
uv run --locked --group runtime python scripts/legacy_currency_inventory.py --import-identities
```

- `transactions` counts one current occurrence per row, regardless of source.
  `additional_originals` counts a second occurrence under `import_account_id`
  when that account ID is present and `import_hash` differs from `hash`.
  Equal fingerprints count once. `detached_originals` counts retained import
  fingerprints without an import account ID; they add no statement occurrence.
- `legacy_keys` counts distinct account and fingerprint pairs. `currency_keys`
  counts distinct triples of account, fingerprint and recognized currency
  after trimming and uppercasing the code.
  `mixed_keys` counts legacy keys with at least two such codes. For example,
  two USD occurrences and one CHF occurrence under one key give three
  occurrences, one legacy key, two currency keys and one mixed key. This is
  not evidence that any of the three purchases should be removed.
- Both occurrences use the transaction label, or **only if blank or NULL**,
  the current account label. `unresolved_occurrences` counts occurrences
  with no recognized code, including explicit unknowns. These still contribute
  to `legacy_keys` but not `currency_keys`. `moved_blank_originals` counts
  additional originals with a different account ID and no transaction label.
  Check their statements: 0045 retained the identity available at upgrade,
  not earlier moves or a separate original currency. Inferred labels are
  unconfirmed for both current and original occurrences.

This checks stored exact keys, not whether each digest still matches the
editable fields. For example, splitting off a refund can reduce the remaining
amount without changing its stored hash. The inventory does not simulate bank
matching or workbook reservations, and it does not change live replay. A zero
mixed count cannot rule out a previously skipped import.

## Read-only historical valuation preflight

Use the [inventory setup](#read-only-legacy-currency-inventory) on a protected
copy at schema **0049, 0050, 0051 or 0052** with read access to `transactions`, `accounts`, `users`
and `exchange_rates`. Set exactly one of `MONORI_DB` and `MONORI_DATABASE_URL`.
Run from the repository root:

```sh
uv run --locked --group runtime python -m scripts.currency_valuation_preflight
```

The command streams transactions and stored quotes in date order in one
read-only snapshot (SQLite `mode=ro` or PostgreSQL repeatable read with two
server-side cursors). It checks every transaction, including hidden rows,
without fetching rates, changing data or running migrations. Keep the aggregate
JSON private. Exit 2 with no report means the scan failed: check target,
permissions, schema and data integrity. Exit 0 means the scan completed,
**not** that the ledger is ready for backfill or activation.

Each map sums to `transactions`; omitted counts are zero:

- `resolution` matches the inventory. `reporting` and `account` group the
  first outcome per transaction by `explicit`, `inferred_unconfirmed` or
  `unresolved`. Recognized codes are trimmed and uppercased for the check only.
  Unknown explicit codes never fall back to the account. A current account
  currency cannot prove a blank row's original denomination: verify inferred
  rows against historical evidence even if they look convertible.
- `base_amount` and `actual_account_amount` count stored `null`, `negative`,
  `zero`, `positive` and `invalid` values. A stored reporting amount is not
  evidence of correct pricing. The check always recomputes from the original
  signed amount. A valid non-NULL bank posting, including zero, yields
  `account` outcome `actual` instead of requiring native conversion. It never
  supplies a reporting price. With NULL, check the account conversion instead.

Investigate missing accounts, owners, missing or unknown currencies, invalid
transaction dates and missing or invalid signed amounts first. Even a zero
or an override cannot bypass those checks. A bad owner reporting code blocks
only `reporting`; an invalid override blocks only `account`.

For valid inputs, zero and same-currency amounts need no quote
(`no_quote_needed`). Like `to_base`, the preflight skips quotes for zero.
In contrast, `rates.convert` looks up both legs across currencies even for zero.
Otherwise `convertible` means MFK could convert using
exact quotes on or before the local transaction day, with RUB at 1/1.
For `missing_source_rate`, `missing_target_rate` or `missing_both_rates`,
check publication dates for the original currency and the respective target
(owner's reporting or linked account currency). Review `invalid_rate` and
`overflow` separately; never substitute a later quote or assume parity.
For example, `inferred_unconfirmed/convertible` in `reporting` is a hypothetical
price, not authorization to rewrite a transaction. The command does not check
opening balances, verify historical account changes or enable any workflow.

## Offline reporting backfill rehearsal

**Disposable, isolated 0049, 0050, 0051 or 0052 clone only. Never run on a live database or promote
this copy.** Verify the backup and [preflight](#read-only-historical-valuation-preflight)
first. Fence all other writers for the entire run, including old servers,
sync jobs, admin SQL and quote changes. Each applied batch takes the application
write lock before reading; it cannot prove isolation between batches or stop
external SQL. Discard the clone to undo the rehearsal.

Preview and apply require exactly one `alembic_version` row naming one of those
four revisions. Revision 0052 adds only onboarding progress, which neither
operation reads or changes. Missing, multiple or unreviewed revisions stop the
batch before scanning.

Unset `MONORI_DB` and `MONORI_DATABASE_URL`. Set only `MONORI_CLONE_DB` to an
existing SQLite copy or `MONORI_CLONE_DATABASE_URL` to a protected PostgreSQL
clone URL with explicit host and database. Use clone-only credentials with
preflight reads, revision access, permission to update `transactions.base_amount`
and the rights needed by ledger revision triggers. From the repository root:

```sh
uv run --locked --group runtime python -m scripts.currency_valuation_backfill --limit 100
```

This previews one batch (default 100, maximum 500). Keep the JSON private.
After review, add `--apply-to-fenced-clone` to confirm isolation and start
again **without** a preview checkpoint. Keep the same mode for each subsequent
invocation, adding `--resume=VALUE` with the exact previous `resume` string
(last scanned ID and frozen maximum, even for an entirely unresolved batch).
Stop at `null`. Exit 2 means no usable checkpoint: check the clone, revision,
permissions and inputs. Non-text currency labels abort the entire batch, even
empty SQLite BLOBs. Applied batches commit atomically before reporting; after
a lost response retry the same batch. If isolation was lost, start on a fresh copy.

`outcomes` partitions `scanned`. Only explicit registry currencies qualify,
using preflight's dated reporting valuation. `would_fill` becomes `filled`
for NULL `base_amount` only. Real updates advance ledger revisions. Existing
values, including zero, are checked (`matches` or `mismatch`), never overwritten.
`unverified/` prefixes a reason when an existing value cannot be checked.
Review all discrepancies and unpriced rows manually. Blank currencies stay
untouched even when the linked account suggests a code (`inferred_unconfirmed`):
current metadata is not proof of historical denomination. Neither command
changes currency labels, bank postings, hashes or live deduplication. A complete
scan does not authorize inference, deployment or feature activation.
