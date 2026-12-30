# Copyright (c) 2026
"""
Mocked Bank of Russia publications, refresh and backfill.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from monori.server.app import bank_of_russia, db, rate_refresh
from monori.server.app.bank_of_russia import fetch_cbr, parse_cbr
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.rate_refresh import BackfillResult, backfill, missing_days, refresh
from monori.server.app.rates import (
    SOURCE_CBR,
    SOURCE_MANUAL,
    RateUnavailableError,
    StoreStats,
    rate_on,
    rate_table,
    store_rates,
    stored_rate,
)


@pytest.fixture
def quotes(tmp_path: Path) -> Iterator[DatabaseConnection]:
    with closing(db.connect(tmp_path / "rates.db")) as c:
        yield c


CBR_FEED = """
<?xml version="1.0" encoding="windows-1251"?>
<ValCurs Date="01.07.2025" name="Foreign Currency Market">
<Valute ID="R01235"><CharCode>USD</CharCode><Nominal>1</Nominal>
<Name>Доллар США</Name><Value>78,5284</Value><VunitRate>78,5284</VunitRate></Valute>
<Valute><CharCode>EUR</CharCode><Nominal>1</Nominal><Value>92,2672</Value></Valute>
<Valute><CharCode>GBP</CharCode><Nominal>1</Nominal><Value>107,7017</Value></Valute>
<Valute><CharCode>CHF</CharCode><Nominal>1</Nominal><Value>98,4435</Value></Valute>
<Valute><CharCode>KZT</CharCode><Nominal>100</Nominal><Value>15,0903</Value></Valute>
<Valute><CharCode>BYN</CharCode><Nominal>1</Nominal><Value>26,4780</Value></Valute>
<Valute><CharCode>GEL</CharCode><Nominal>1</Nominal><Value>28,8326</Value></Valute>
<Valute><CharCode>AMD</CharCode><Nominal>100</Nominal><Value>20,4251</Value></Valute>
<Valute><CharCode>TRY</CharCode><Nominal>10</Nominal><Value>19,7416</Value></Valute>
<Valute><CharCode>AED</CharCode><Nominal>1</Nominal><Value>21,3828</Value></Valute>
<Valute><CharCode>CNY</CharCode><Nominal>1</Nominal><Value>10,9298</Value></Valute>
<Valute><CharCode>RSD</CharCode><Nominal>100</Nominal><Value>78,6195</Value></Valute>
</ValCurs>
""".strip()


def _feed_client(payload: str = CBR_FEED) -> httpx.Client:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload.encode("windows-1251"))

    return httpx.Client(transport=httpx.MockTransport(respond))


def test_fetch_cbr_reduces_the_offline_publication_to_rubles_per_unit() -> None:
    with _feed_client() as client:
        day, values = fetch_cbr("2025-07-01", client)
        assert not client.is_closed
    assert day == "2025-07-01"
    assert values == {
        "USD": (196321, 2500),
        "EUR": (57667, 625),
        "GBP": (1077017, 10000),
        "CHF": (196887, 2000),
        "KZT": (150903, 1000000),
        "BYN": (13239, 500),
        "GEL": (144163, 5000),
        "AMD": (204251, 1000000),
        "TRY": (24677, 12500),
        "AED": (53457, 2500),
        "CNY": (54649, 5000),
        "RSD": (157239, 200000),
    }


@pytest.mark.parametrize(
    "day", ["", "20250701", "2025-02-29", "2025-07-01T10:00:00", "2025-07-01x"]
)
def test_cbr_rejects_noncanonical_days_before_http_or_sql(
    quotes: DatabaseConnection, day: str
) -> None:
    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid calendar day reached the feed")

    assert isinstance(quotes, sqlite3.Connection)
    statements: list[str] = []
    quotes.set_trace_callback(statements.append)
    with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as client:
        with pytest.raises(ValueError, match="expected a valid YYYY-MM-DD date"):
            refresh(quotes, day, client)
        with pytest.raises(ValueError, match="expected a valid YYYY-MM-DD date"):
            backfill(quotes, today=day, client=client)
    assert statements == []


def test_refresh_rejects_concatenated_bulletins_before_writing(quotes: DatabaseConnection) -> None:
    second = CBR_FEED.split("?>", 1)[1].replace("01.07.2025", "02.07.2025")
    payload = CBR_FEED + second.replace("78,5284", "99,0")
    with _feed_client(payload) as client, pytest.raises(httpx.DecodingError) as error:
        refresh(quotes, "2025-07-02", client)
    assert error.value.request.url.params["date_req"] == "02/07/2025"
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None
    assert parse_cbr(payload) == {}


def test_parse_cbr_uses_only_direct_quotes_and_ignores_comments() -> None:
    payload = """
    <ValCurs Date="01.07.2025">
        <Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>78,5284</Value></Valute>
        <!-- <Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>99,0</Value></Valute> -->
        <Other><Valute><CharCode>EUR</CharCode><Nominal>1</Nominal><Value>3,0</Value></Valute></Other>
    </ValCurs>
    """
    assert parse_cbr(payload) == {"USD": (196321, 2500)}
    with _feed_client(payload) as client:
        assert fetch_cbr("2025-07-02", client) == ("2025-07-01", {"USD": (196321, 2500)})


@pytest.mark.parametrize(
    "payload",
    [
        '<Other Date="01.07.2025"><Valute/></Other>',
        '<!DOCTYPE ValCurs><ValCurs Date="01.07.2025"/>',
        (
            '<!DOCTYPE ValCurs [<!ENTITY rate "99,0">]><ValCurs Date="01.07.2025">'
            "<Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>&rate;</Value></Valute>"
            "</ValCurs>"
        ),
        '<?xml version="1.0" encoding="bad-encoding"?><ValCurs Date="01.07.2025"/>',
    ],
)
def test_refresh_rejects_invalid_or_unsafe_xml(quotes: DatabaseConnection, payload: str) -> None:
    with (
        _feed_client(payload) as client,
        pytest.raises(httpx.DecodingError, match=r"^CBR feed has invalid XML$"),
    ):
        refresh(quotes, "2025-07-01", client)
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None


USD = "<Valute><CharCode>USD</CharCode><Nominal>1</Nominal><Value>78,5</Value></Valute>"
EUR = USD.replace("USD", "EUR").replace("78,5", "92,0")
CONFLICT = USD.replace("USD", " usd ").replace("78,5", "99,0")


def _bulletin(entries: str) -> str:
    return f'<ValCurs Date="01.07.2025">{entries}</ValCurs>'


@pytest.mark.parametrize(
    "entry",
    [
        USD + CONFLICT,
        CONFLICT + USD,
        USD.replace("USD", "USD<x/>"),
        USD.replace("1</Nominal>", "1<x/>00</Nominal>"),
        USD.replace("78,5", "78,5<x/>284"),
        *(
            USD.replace(f"</{tag}>", f"</{tag}><{tag}/>")
            for tag in ("CharCode", "Nominal", "Value")
        ),
        *(
            USD.replace(f"<{tag}>", "<Other>").replace(f"</{tag}>", "</Other>")
            for tag in ("CharCode", "Nominal", "Value")
        ),
        USD.replace("USD", "US1"),
        USD.replace("1</Nominal>", "0</Nominal>"),
        USD.replace("1</Nominal>", "1 0</Nominal>"),
        *(USD.replace("78,5", value) for value in ("", "NaN", "0,0", "1e3", "01,00")),
    ],
)
def test_refresh_rejects_damaged_or_ambiguous_quotes_before_any_write(
    quotes: DatabaseConnection, entry: str
) -> None:
    payload = _bulletin(EUR + entry)
    with _feed_client(payload) as client, pytest.raises(httpx.DecodingError):
        refresh(quotes, "2025-07-01", client)
    assert quotes.execute("SELECT 1 FROM exchange_rates").fetchone() is None
    assert parse_cbr(payload) == {}


def test_refresh_leaves_damaged_publication_retryable(quotes: DatabaseConnection) -> None:
    day = "2025-07-01"
    store_rates(quotes, day, {"GBP": (101, 1)}, SOURCE_MANUAL)
    entries = USD + EUR + USD.replace("USD", "GBP")
    with (
        _feed_client(_bulletin(entries.replace("92,0", "bad"))) as client,
        pytest.raises(httpx.DecodingError),
    ):
        refresh(quotes, day, client)
    assert stored_rate(quotes, "USD", day) is None
    assert missing_days(quotes, 0, day) == [day]
    with _feed_client(_bulletin(entries)) as client:
        result = backfill(quotes, 0, day, client)
    assert missing_days(quotes, 0, day) == []
    assert rate_on(quotes, "EUR", day) == ((92, 1), day, SOURCE_CBR)
    assert rate_on(quotes, "GBP", day) == ((101, 1), day, SOURCE_MANUAL)
    assert result.stats == StoreStats(3, 2, 1, 0)


@pytest.mark.parametrize(
    "entries", ["", "<Valute/>", USD.replace("USD", "JPY"), USD.replace("USD", "RUB")]
)
def test_backfill_rejects_bulletins_without_usable_quotes(
    quotes: DatabaseConnection, entries: str
) -> None:
    day = "2025-07-01"
    with _feed_client(_bulletin(entries)) as client:
        with pytest.raises(
            httpx.DecodingError, match=r"^CBR feed has invalid or missing quotes$"
        ) as error:
            refresh(quotes, day, client)
        assert error.value.request.url.params["date_req"] == "01/07/2025"
        result = backfill(quotes, 0, day, client)
    assert quotes.execute("SELECT 1 FROM exchange_rates").fetchone() is None
    assert result == BackfillResult(1, 0, StoreStats(0, 0, 0, 0), day, "invalid_feed")


def test_backfill_accepts_equivalent_duplicates_and_all_protected_quotes(
    quotes: DatabaseConnection,
) -> None:
    day = "2025-07-01"
    store_rates(quotes, day, {"USD": (81, 1)}, SOURCE_MANUAL)
    with _feed_client(_bulletin(USD + USD.replace("78,5", "78.500"))) as client:
        result = backfill(quotes, 0, day, client)
    assert rate_on(quotes, "USD", day) == ((81, 1), day, SOURCE_MANUAL)
    assert result == BackfillResult(1, 1, StoreStats(1, 0, 1, 0), None, None)


def test_parse_cbr_reduces_the_decimal_and_nominal_together() -> None:
    assert parse_cbr("""
        <ValCurs>
        <Valute><CharCode> amd </CharCode><Nominal>1 000</Nominal><Value>20.43</Value></Valute>
        <Valute><CharCode>EUR</CharCode><Nominal>3</Nominal><Value>1,0000</Value></Valute>
        <Valute><CharCode>USD</CharCode><Nominal>1</Nominal>
        <Value>9223372036854775807,0000</Value></Valute>
        <Valute><CharCode>CHF</CharCode><Nominal>9223372036854775807</Nominal>
        <Value>1,0</Value></Valute>
        <Valute><CharCode>GBP</CharCode><Nominal>3</Nominal>
        <Value>9223372036854775809,0</Value></Valute>
        </ValCurs>
    """) == {
        "AMD": (2043, 100000),
        "EUR": (1, 3),
        "USD": (2**63 - 1, 1),
        "CHF": (1, 2**63 - 1),
        "GBP": ((2**63 + 1) // 3, 1),
    }


@pytest.mark.parametrize(
    ("nominal", "value"),
    [("1", "9223372036854775808,0"), (str(2**62), "0.5")],
)
def test_parse_cbr_rejects_quotes_outside_signed_64_bit_range(nominal: str, value: str) -> None:
    payload = (
        f"<ValCurs><Valute><CharCode>USD</CharCode><Nominal>{nominal}</Nominal>"
        f"<Value>{value}</Value></Valute></ValCurs>"
    )
    assert parse_cbr(payload) == {}


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        (httpx.Timeout(None), httpx.Timeout(10)),
        (
            httpx.Timeout(30, connect=1.5, write=0, pool=None),
            httpx.Timeout(10, connect=1.5, write=0),
        ),
        (httpx.Timeout(float("inf"), read=2), httpx.Timeout(10, read=2)),
    ],
)
def test_fetch_cbr_bounds_each_timeout_without_changing_the_shared_client(
    configured: httpx.Timeout, expected: httpx.Timeout
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.extensions["timeout"] == expected.as_dict()
        return httpx.Response(200, text=CBR_FEED)

    original = configured.as_dict()
    with httpx.Client(transport=httpx.MockTransport(respond), timeout=configured) as client:
        assert fetch_cbr("2025-07-01", client)[1]["USD"] == (196321, 2500)
        assert client.timeout.as_dict() == original


def test_fetch_cbr_requests_the_utc_day_and_closes_its_own_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert str(request.url.copy_with(query=None)) == "https://www.cbr.ru/scripts/XML_daily.asp"
        assert dict(request.url.params) == {"date_req": "01/07/2025"}
        return httpx.Response(200, text=CBR_FEED)

    client = httpx.Client(transport=httpx.MockTransport(respond))

    def owned(*, timeout: float) -> httpx.Client:
        assert timeout == 10
        return client

    monkeypatch.setattr(httpx, "Client", owned)
    monkeypatch.setattr(bank_of_russia, "today_iso", lambda: "2025-07-01")
    assert fetch_cbr()[1]["USD"] == (196321, 2500)
    assert client.is_closed


@pytest.mark.parametrize(
    ("date_attribute", "message"),
    [
        ("", "CBR feed has no publication date"),
        ('Date="1.7.2025"', "CBR feed has no publication date"),
        ('Date="32.07.2025"', "CBR feed has an invalid publication date"),
        ('Date="07.07.2025"', "CBR feed publication is later than the requested day"),
    ],
)
def test_refresh_rejects_unusable_publication_dates(
    quotes: DatabaseConnection, date_attribute: str, message: str
) -> None:
    payload = CBR_FEED.replace('Date="01.07.2025"', date_attribute)
    with _feed_client(payload) as client, pytest.raises(httpx.DecodingError) as error:
        refresh(quotes, "2025-07-06", client)
    assert str(error.value) == message
    assert error.value.request.url.params["date_req"] == "06/07/2025"
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None


def test_refresh_rejects_truncated_feeds_before_writing(quotes: DatabaseConnection) -> None:
    with (
        _feed_client(CBR_FEED.removesuffix("</ValCurs>")) as client,
        pytest.raises(httpx.DecodingError, match=r"^CBR feed has invalid XML$"),
    ):
        refresh(quotes, "2025-07-01", client)
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None


def test_refresh_preserves_weekend_publication_and_marks_it_stale(
    quotes: DatabaseConnection,
) -> None:
    payload = CBR_FEED.replace("01.07.2025", "05.07.2025").replace("78,5284", "79,0000")
    with _feed_client(payload) as client:
        assert refresh(quotes, "2025-07-06", client) == StoreStats(12, 12, 0, 0)
    assert rate_on(quotes, "USD", "2025-07-06") == ((79, 1), "2025-07-05", SOURCE_CBR)
    with pytest.raises(RateUnavailableError, match="no exchange rate for USD"):
        rate_on(quotes, "USD", "2025-07-04")
    assert missing_days(quotes, days_back=1, today="2025-07-06") == ["2025-07-06"]
    table = {row["code"]: row for row in rate_table(quotes, "2025-07-06")}
    assert table["USD"]["stale"] is True
    assert table["RUB"]["stale"] is False


def test_refresh_preserves_a_quote_beyond_binary64_precision(quotes: DatabaseConnection) -> None:
    payload = CBR_FEED.replace("78,5284", "900719925474099.3")
    with _feed_client(payload) as client:
        refresh(quotes, "2025-07-01", client)
    assert rate_on(quotes, "USD", "2025-07-01") == (
        (9007199254740993, 10),
        "2025-07-01",
        SOURCE_CBR,
    )
    row = next(row for row in rate_table(quotes, "2025-07-01") if row["code"] == "USD")
    assert (row["numerator"], row["denominator"]) == ("9007199254740993", "10")


def test_refresh_replaces_a_feed_quote_but_not_a_manual_override(
    quotes: DatabaseConnection,
) -> None:
    store_rates(quotes, "2025-07-01", {"USD": (241, 3)}, SOURCE_MANUAL)
    store_rates(quotes, "2025-07-01", {"EUR": (81, 1)}, SOURCE_CBR)
    with _feed_client() as client:
        assert refresh(quotes, "2025-07-06", client) == StoreStats(12, 11, 1, 0)
    assert rate_on(quotes, "USD", "2025-07-06") == ((241, 3), "2025-07-01", SOURCE_MANUAL)
    assert rate_on(quotes, "EUR", "2025-07-06") == ((57667, 625), "2025-07-01", SOURCE_CBR)


def test_backfill_includes_manual_only_days_but_skips_publications(
    quotes: DatabaseConnection,
) -> None:
    store_rates(quotes, "2025-07-01", {"USD": (181, 2)}, SOURCE_MANUAL)
    store_rates(quotes, "2025-07-02", {"EUR": (90, 1)}, SOURCE_CBR)
    assert missing_days(quotes, days_back=2, today="2025-07-03") == ["2025-07-03", "2025-07-01"]
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        day = request.url.params["date_req"]
        asked.append(day)
        return httpx.Response(200, text=CBR_FEED.replace("01.07.2025", day.replace("/", ".")))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert backfill(quotes, days_back=2, today="2025-07-03", client=client) == BackfillResult(
            2, 2, StoreStats(24, 23, 1, 0), None, None
        )
        assert not client.is_closed
    assert asked == ["03/07/2025", "01/07/2025"]
    assert missing_days(quotes, days_back=2, today="2025-07-03") == []
    assert rate_on(quotes, "USD", "2025-07-01") == ((181, 2), "2025-07-01", SOURCE_MANUAL)
    assert rate_on(quotes, "EUR", "2025-07-01") == ((57667, 625), "2025-07-01", SOURCE_CBR)


def test_backfill_without_gaps_needs_no_client(
    quotes: DatabaseConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = "2025-07-01"
    store_rates(quotes, day, {"USD": (81, 1)}, SOURCE_CBR)
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: pytest.fail("unexpected client"))
    result = backfill(quotes, 0, day)
    assert result == BackfillResult(0, 0, StoreStats(0, 0, 0, 0), None, None)


def test_backfill_defaults_to_today_and_the_previous_thirty_days(
    quotes: DatabaseConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rate_refresh, "today_iso", lambda: "2025-07-31")
    days = missing_days(quotes)
    assert len(days) == 31
    assert (days[0], days[-1]) == ("2025-07-31", "2025-07-01")
    with _feed_client(CBR_FEED.replace("01.07.2025", "30.06.2025")) as client:
        assert backfill(quotes, client=client).successful == 31


@pytest.mark.parametrize(
    ("status", "body"), [(503, CBR_FEED), (200, "<ValCurs>"), (200, _bulletin(USD + "<Valute/>"))]
)
def test_backfill_stops_at_the_first_feed_failure_and_keeps_prior_quotes(
    quotes: DatabaseConnection, status: int, body: str
) -> None:
    asked: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert isinstance(quotes, sqlite3.Connection)
        assert not quotes.in_transaction
        asked.append(request.url.params["date_req"])
        if len(asked) == 1:
            return httpx.Response(200, text=CBR_FEED.replace("01.07.2025", "03.07.2025"))
        return httpx.Response(status, text=body)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = backfill(quotes, days_back=2, today="2025-07-03", client=client)
        assert not client.is_closed
    assert result == BackfillResult(
        2,
        1,
        StoreStats(12, 12, 0, 0),
        "2025-07-02",
        "http_status" if status == 503 else "invalid_feed",
    )
    assert asked == ["03/07/2025", "02/07/2025"]
    assert rate_on(quotes, "USD", "2025-07-03") == ((196321, 2500), "2025-07-03", SOURCE_CBR)
    assert missing_days(quotes, days_back=2, today="2025-07-03") == ["2025-07-02", "2025-07-01"]
    quotes.rollback()
    assert stored_rate(quotes, "USD", "2025-07-03") is None


def test_backfill_stops_when_offline(quotes: DatabaseConnection) -> None:
    def offline(request: httpx.Request) -> httpx.Response:
        message = "offline"
        raise httpx.ConnectError(message, request=request)

    with httpx.Client(transport=httpx.MockTransport(offline)) as client:
        assert backfill(quotes, today="2025-07-01", client=client) == BackfillResult(
            1, 0, StoreStats(0, 0, 0, 0), "2025-07-01", "transport"
        )
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None


def test_backfill_propagates_database_failure_for_caller_rollback(
    quotes: DatabaseConnection,
) -> None:
    quotes.execute(
        "CREATE TRIGGER reject_eur BEFORE INSERT ON exchange_rates WHEN NEW.code='EUR'"
        " BEGIN SELECT RAISE(ABORT, 'rejected quote'); END"
    )
    with _feed_client() as client, pytest.raises(sqlite3.IntegrityError, match="rejected quote"):
        backfill(quotes, days_back=0, today="2025-07-01", client=client)
    assert stored_rate(quotes, "USD", "2025-07-01") is not None
    quotes.rollback()
    assert quotes.execute("SELECT 1 FROM exchange_rates LIMIT 1").fetchone() is None


@pytest.mark.parametrize("last_status", [200, 503])
def test_backfill_reuses_and_closes_one_owned_client(
    quotes: DatabaseConnection, monkeypatch: pytest.MonkeyPatch, last_status: int
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        status = 200 if request.url.params["date_req"] == "02/07/2025" else last_status
        return httpx.Response(status, text=CBR_FEED)

    client = httpx.Client(transport=httpx.MockTransport(respond))

    def owned(*, timeout: float) -> httpx.Client:
        assert timeout == 10
        return client

    monkeypatch.setattr(httpx, "Client", owned)
    result = backfill(quotes, 1, "2025-07-02")
    assert client.is_closed
    assert result.attempted == 2
    assert result.successful == (2 if last_status == 200 else 1)
