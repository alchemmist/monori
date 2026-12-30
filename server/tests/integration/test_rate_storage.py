# Copyright (c) 2026
"""
Exercise the same quote upserts on SQLite and the disposable PostgreSQL backend.
"""

from contextlib import closing

import pytest

from monori.server.app import db
from monori.server.app.rates import SOURCE_MANUAL, convert, rate_on, rate_table, store_rates

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("anon")
def test_store_rates_distinguishes_updates_and_inserts_from_skips() -> None:
    day = "2024-02-29"
    with closing(db.connect()) as c:
        store_rates(c, day, {"USD": (80, 1)}, SOURCE_MANUAL)
        store_rates(c, day, {"EUR": (93, 1)})
        batch = {"USD": (81, 1), "EUR": (94, 1), "CHF": (0, 1), "GBP": (110, 1), "RUB": (1, 1)}
        stats = store_rates(c, day, batch)
        assert stats.submitted == 5
        assert stats.written == 2
        assert stats.protected == 1
        assert stats.invalid == 2
        assert rate_on(c, "USD", day) == ((80, 1), day, "manual")
        assert rate_on(c, "EUR", day) == ((94, 1), day, "cbr")
        assert rate_on(c, "GBP", day) == ((110, 1), day, "cbr")


@pytest.mark.usefixtures("anon")
def test_rate_table_and_conversion_use_exact_dated_components() -> None:
    day = "2026-01-02"
    with closing(db.connect()) as c:
        store_rates(c, "2026-01-01", {"USD": (1, 1), "EUR": (2, 1)})
        store_rates(c, day, {"USD": (2**53 + 1, 2**53)}, SOURCE_MANUAL)
        store_rates(c, "2026-01-03", {"EUR": (3, 1)})
        table = rate_table(c, day)
        assert [row["code"] for row in table] == ["RUB", "USD", "EUR"]
        assert table[1]["numerator"] == "9007199254740993"
        assert table[1]["source"] == "manual"
        assert table[2]["day"] == "2026-01-01"
        assert table[2]["stale"] is True
        assert convert(c, 1, "USD", "EUR", day) == 1
