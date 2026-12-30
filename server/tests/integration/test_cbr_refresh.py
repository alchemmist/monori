# Copyright (c) 2026
"""
Check publication storage and backfill on SQLite and disposable PostgreSQL.
"""

from contextlib import closing

import httpx
import pytest

from monori.server.app import db
from monori.server.app.rate_refresh import BackfillResult, backfill, missing_days, refresh
from monori.server.app.rates import (
    SOURCE_MANUAL,
    StoreStats,
    rate_on,
    store_rates,
)


@pytest.mark.integration
@pytest.mark.usefixtures("anon")
def test_cbr_counts_only_parsed_quotes_and_protects_manual_rows() -> None:
    payload = """
    <ValCurs Date="01.07.2025">
        <Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>78,5284</Value></Valute>
        <Valute><CharCode>AMD</CharCode><Nominal>100</Nominal><Value>20,4251</Value></Valute>
        <Valute><CharCode>JPY</CharCode><Nominal>100</Nominal><Value>54,0</Value></Valute>
    </ValCurs>
    """
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=payload))
    day = "2025-07-01"
    with closing(db.connect()) as c, httpx.Client(transport=transport) as client:
        store_rates(c, day, {"USD": (241, 3)}, SOURCE_MANUAL)
        assert missing_days(c, 0, day) == [day]
        assert backfill(c, 0, day, client) == BackfillResult(
            1, 1, StoreStats(3, 1, 1, 1), None, None
        )
        assert missing_days(c, 0, day) == []
        assert refresh(c, "2025-07-02", client) == StoreStats(3, 1, 1, 1)
        assert rate_on(c, "USD", day) == ((241, 3), day, "manual")
        assert rate_on(c, "AMD", "2025-07-02") == ((204251, 1000000), day, "cbr")
