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
