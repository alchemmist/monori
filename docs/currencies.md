# Currency registry

The server and web registries list RUB, USD, EUR, GBP, CHF, KZT, BYN, GEL,
AMD, TRY, AED, CNY and RSD. Each uses two decimal places: 100 minor units
make one major unit. RUB is the default and the designated conversion pivot.
The registry alone does not convert amounts or change reporting totals.

Lookup trims whitespace and uppercases codes. Unknown historical labels remain
readable by code, while the server registry validator rejects unsupported codes.
The account form still offers its original twelve choices. An existing CHF or
other off-list label stays selectable on that account without becoming a new
choice elsewhere.
