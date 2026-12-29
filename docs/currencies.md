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
CHF is in the catalog but not offered for new accounts. The account editor only offers a picker on creation;
existing accounts display their stored code read-only. **Budget and analytics
require a single currency**, including tracking accounts and accounts with zero
opening balance. The snapshot kernel rejects mixed codes (`currency_mismatch`).

While loading or if the request fails, the picker shows the current code
(RUB for a new account) and is disabled. A failure is shown in the form; reopening it
retries the request.
