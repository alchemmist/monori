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
(Bank of Russia). The backend does not fetch or bundle any quotes. If a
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

## Account picker

`GET /api/currencies` returns the ordered catalog as a JSON array. It is public
so the demo can use the same static metadata without an account. Each entry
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
Keep the counts private and review discrepancies separately. Inference uses
current account metadata. If an account changed currency, an older transaction
with a blank label may have used a different currency. Inferred counts alone
do not authorize automatic backfill. This report does not rewrite, price or
migrate rows, and a successful run is not an activation check.
