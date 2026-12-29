# Currency registry

The server registry lists RUB, USD, EUR, GBP, CHF, KZT, BYN, GEL, AMD, TRY,
AED, CNY and RSD. Each uses two decimal places: 100 minor units make one
major unit. RUB is the default and the designated conversion pivot. The
registry alone does not convert amounts or change reporting totals.

Lookup trims whitespace and uppercases codes. Unknown historical labels remain
readable by code, while the server registry validator rejects unsupported codes.

## Account picker

`GET /api/currencies` returns the ordered catalog as a JSON array. It is public
so the demo can use the same static metadata without an account. Each entry
has `code`, `name`, `symbol`, `minorUnits` and a boolean `accountPicker`.
The picker offers the twelve entries with `accountPicker: true` in server order.
CHF is in the catalog but not offered for new accounts. An existing CHF or
other off-list code stays selectable on that account only.

The first account editor requests the catalog. Editors share the in-flight
request and cache a successful response in memory until the page reloads.
While loading or if the request fails, the picker shows the current code
(RUB for a new account) and is disabled. Other edits can still be saved
without changing the currency. A failure is shown in the form; reopening it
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
