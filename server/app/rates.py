# Copyright (c) 2026
"""
Resolve stored ruble quotes for the financial kernel.

The source label ``cbr`` identifies the Central Bank of the Russian Federation
(Bank of Russia). Only explicit feed requests use the network.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

import httpx
import monori_mfk
from defusedxml.ElementTree import ParseError, fromstring

from .currencies import CURRENCIES, PIVOT_CURRENCY, normalize
from .db_records import row_int, row_str
from .db_types import DatabaseConnection, DatabaseRow

CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"
CBR_TIMEOUT = 10

PUBLICATION_DATE_RE = re.compile(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}")
CHAR_CODE_RE = re.compile(r"[A-Za-z]{3}")
NOMINAL_RE = re.compile(r"[1-9][0-9]{0,18}|[1-9][0-9]{0,2}(?: [0-9]{3}){1,6}")
VALUE_RE = re.compile(r"(?:0|[1-9][0-9]{0,63})[.,][0-9]{1,64}")

SOURCE_CBR = "cbr"
SOURCE_MANUAL = "manual"

type Rate = tuple[int, int]
type Quote = tuple[Rate, str, str]


class RateUnavailableError(Exception):
    """
    Raised when no rate is known for a currency on the requested day.
    """


def today_iso() -> str:
    """
    Return today's UTC calendar date.
    """
    return datetime.now(UTC).date().isoformat()


def _calendar_day(day: str) -> date:
    message = "expected a valid YYYY-MM-DD date"
    try:
        parsed = date.fromisoformat(day)
    except ValueError as error:
        raise ValueError(message) from error
    if parsed.isoformat() != day:
        raise ValueError(message)
    return parsed


def _valid_component(value: int) -> bool:
    return type(value) is int and 0 < value < 2**63


def _valid_rate(rate: tuple[int, ...]) -> bool:
    match rate:
        case numerator, denominator:
            return _valid_component(numerator) and _valid_component(denominator)
        case _:
            return False


@dataclass(frozen=True)
class StoreStats:
    """
    Count submitted entries and their mutually exclusive upsert outcomes.
    """

    submitted: int
    written: int
    protected: int
    invalid: int


def store_rates(
    c: DatabaseConnection,
    day: str,
    rates: Mapping[str, Rate],
    source: str = SOURCE_CBR,
) -> StoreStats:
    """
    Write valid quotes and report writes, protected manual rows and invalid entries.
    """
    publication = _calendar_day(day)
    written = protected = invalid = 0
    for raw_code, rate in rates.items():
        code = normalize(raw_code, "")
        if code not in CURRENCIES or code == PIVOT_CURRENCY or not _valid_rate(rate):
            invalid += 1
            continue
        cursor = c.execute(
            "INSERT INTO exchange_rates (day, code, numerator, denominator, source)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(day, code) DO UPDATE SET"
            " numerator=excluded.numerator, denominator=excluded.denominator,"
            " source=excluded.source"
            " WHERE exchange_rates.source <> 'manual' OR excluded.source = 'manual'",
            (publication.isoformat(), code, *rate, source),
        )
        if cursor.rowcount:
            written += 1
        else:
            protected += 1
    return StoreStats(len(rates), written, protected, invalid)


def stored_rate(c: DatabaseConnection, code: str, day: str) -> DatabaseRow | None:
    """
    Return the latest stored publication on or before the requested day.
    """
    return _stored_rate(c, code, _calendar_day(day))


def _stored_rate(c: DatabaseConnection, code: str, day: date) -> DatabaseRow | None:
    row: DatabaseRow | None = c.execute(
        "SELECT day, numerator, denominator, source FROM exchange_rates"
        " WHERE code=? AND day<=? ORDER BY day DESC LIMIT 1",
        (code, day.isoformat()),
    ).fetchone()
    return row


def _quote(row: DatabaseRow) -> Quote:
    rate = row_int(row, "numerator"), row_int(row, "denominator")
    return rate, row_str(row, "day"), row_str(row, "source")


def _pivot(day: date) -> Quote:
    return (1, 1), day.isoformat(), "pivot"


def rate_on(c: DatabaseConnection, code: str, day: str) -> Quote:
    """
    Return rubles per unit, publication day and source, without looking ahead.
    """
    return _rate_on(c, normalize(code), _calendar_day(day))


def _rate_on(c: DatabaseConnection, code: str, day: date) -> Quote:
    if code == PIVOT_CURRENCY:
        return _pivot(day)
    row = _stored_rate(c, code, day)
    if row is not None:
        return _quote(row)
    message = f"no exchange rate for {code}"
    raise RateUnavailableError(message)


def convert(c: DatabaseConnection, amount: int, src: str, dst: str, day: str) -> int:
    """
    Resolve the two dated quotes and delegate minor-unit conversion to MFK.
    """
    requested = _calendar_day(day)
    src = normalize(src)
    dst = normalize(dst)
    if src == dst:
        return monori_mfk.convert_minor(amount, 1, 1, 1, 1)
    src_rate, _, _ = _rate_on(c, src, requested)
    dst_rate, _, _ = _rate_on(c, dst, requested)
    return monori_mfk.convert_minor(amount, *src_rate, *dst_rate)


def rate_table(c: DatabaseConnection, day: str | None = None) -> list[dict[str, str | bool]]:
    """
    List available quotes with lossless JSON components in registry order.
    """
    requested = _calendar_day(today_iso() if day is None else day)
    rows = c.execute(
        """
        WITH latest AS (
            SELECT code, MAX(day) AS day
            FROM exchange_rates
            WHERE day <= ?
            GROUP BY code
        )
        SELECT code, day, numerator, denominator, source
        FROM latest JOIN exchange_rates USING (code, day)
        """,
        (requested.isoformat(),),
    )
    quotes = {row_str(row, "code"): _quote(row) for row in rows}
    quotes[PIVOT_CURRENCY] = _pivot(requested)
    table: list[dict[str, str | bool]] = []
    for code in CURRENCIES:
        if code not in quotes:
            continue
        (numerator, denominator), on, source = quotes[code]
        table.append(
            {
                "code": code,
                "numerator": str(numerator),
                "denominator": str(denominator),
                "day": on,
                "source": source,
                "stale": on != requested.isoformat(),
            }
        )
    return table


def _cbr_bulletin(payload: str | bytes) -> tuple[str | None, dict[str, Rate]] | None:
    try:
        root = fromstring(payload, forbid_dtd=True)
    except (ParseError, LookupError, ValueError):
        return None
    if root.tag != "ValCurs":
        return None
    rates = {}
    for entry in root.findall("Valute"):
        code = entry.findtext("CharCode", "").strip()
        nominal = entry.findtext("Nominal", "").strip()
        value = entry.findtext("Value", "").strip()
        if not (
            CHAR_CODE_RE.fullmatch(code)
            and NOMINAL_RE.fullmatch(nominal)
            and VALUE_RE.fullmatch(value)
        ):
            continue
        units = int(nominal.replace(" ", ""))
        total = Fraction(value.replace(",", "."))
        rate = (total / units).as_integer_ratio()
        if _valid_rate(rate):
            rates[code.upper()] = rate
    return root.get("Date"), rates


def parse_cbr(payload: str | bytes) -> dict[str, Rate]:
    """
    Return exact RUB-per-unit quotes from one well-formed CBR bulletin.
    """
    bulletin = _cbr_bulletin(payload)
    return {} if bulletin is None else bulletin[1]


def _cbr_timeout(configured: httpx.Timeout) -> httpx.Timeout:
    limits = {
        phase: seconds if seconds is not None and 0 <= seconds < CBR_TIMEOUT else CBR_TIMEOUT
        for phase, seconds in configured.as_dict().items()
    }
    return httpx.Timeout(**limits)


def fetch_cbr(
    day: str | None = None, client: httpx.Client | None = None
) -> tuple[str, dict[str, Rate]]:
    """
    Fetch one CBR bulletin and return its actual date, which can precede the request.
    """
    requested = _calendar_day(today_iso() if day is None else day)
    params = {"date_req": requested.strftime("%d/%m/%Y")}
    if client is None:
        with httpx.Client(timeout=CBR_TIMEOUT) as owned:
            response = owned.get(CBR_URL, params=params)
    else:
        response = client.get(CBR_URL, params=params, timeout=_cbr_timeout(client.timeout))
    response.raise_for_status()
    bulletin = _cbr_bulletin(response.content)
    if bulletin is None:
        message = "CBR feed has invalid XML"
        raise httpx.DecodingError(message, request=response.request)
    published, rates = bulletin
    if published is None or not PUBLICATION_DATE_RE.fullmatch(published):
        message = "CBR feed has no publication date"
        raise httpx.DecodingError(message, request=response.request)
    try:
        publication = datetime.strptime(published, "%d.%m.%Y").replace(tzinfo=UTC).date()
    except ValueError as error:
        message = "CBR feed has an invalid publication date"
        raise httpx.DecodingError(message, request=response.request) from error
    if publication > requested:
        message = "CBR feed publication is later than the requested day"
        raise httpx.DecodingError(message, request=response.request)
    return publication.isoformat(), rates


def refresh(
    c: DatabaseConnection,
    day: str | None = None,
    client: httpx.Client | None = None,
) -> StoreStats:
    """
    Store parsed quotes under their publication date and report upsert outcomes.
    """
    publication_day, rates = fetch_cbr(day, client=client)
    return store_rates(c, publication_day, rates, source=SOURCE_CBR)


def missing_days(c: DatabaseConnection, days_back: int = 30, today: str | None = None) -> list[str]:
    """
    List calendar days without a CBR publication in the inclusive window, newest first.
    """
    end = _calendar_day(today_iso() if today is None else today)
    start = end - timedelta(days=days_back)
    have = {
        row_str(row, "day")
        for row in c.execute(
            "SELECT DISTINCT day FROM exchange_rates WHERE day BETWEEN ? AND ? AND source=?",
            (start.isoformat(), end.isoformat(), SOURCE_CBR),
        )
    }
    days = ((end - timedelta(days=offset)).isoformat() for offset in range(days_back + 1))
    return [day for day in days if day not in have]


def backfill(
    c: DatabaseConnection,
    days_back: int = 30,
    today: str | None = None,
    client: httpx.Client | None = None,
) -> int:
    """
    Count successful fetches up to the first feed failure, retaining earlier work.
    """
    fetched = 0
    for day in missing_days(c, days_back, today):
        try:
            refresh(c, day, client=client)
        except httpx.HTTPError:
            break
        fetched += 1
    return fetched
