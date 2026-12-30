# Copyright (c) 2026
"""
Fetch and validate exact per-unit quotes from Bank of Russia XML bulletins.
"""

import re
from datetime import UTC, datetime
from fractions import Fraction

import httpx
from defusedxml.ElementTree import ParseError, fromstring

from .currencies import CURRENCIES, PIVOT_CURRENCY
from .rates import Rate, _calendar_day, _valid_rate, today_iso

CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"
CBR_TIMEOUT = 10
SUPPORTED_CODES = CURRENCIES.keys() - {PIVOT_CURRENCY}

PUBLICATION_DATE_RE = re.compile(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}")
CHAR_CODE_RE = re.compile(r"[A-Za-z]{3}")
NOMINAL_RE = re.compile(r"[1-9][0-9]{0,18}|[1-9][0-9]{0,2}(?: [0-9]{3}){1,6}")
VALUE_RE = re.compile(r"(?:0|[1-9][0-9]{0,63})[.,][0-9]{1,64}")


def _parse_rate(nominal: str, value: str) -> Rate | None:
    if not NOMINAL_RE.fullmatch(nominal) or not VALUE_RE.fullmatch(value):
        return None
    units = int(nominal.replace(" ", ""))
    total = Fraction(value.replace(",", "."))
    rate = (total / units).as_integer_ratio()
    return rate if _valid_rate(rate) else None


def _add_quote(rates: dict[str, Rate], fields: dict[str, str]) -> bool:
    code = fields["CharCode"]
    rate = _parse_rate(fields["Nominal"], fields["Value"])
    if not CHAR_CODE_RE.fullmatch(code) or rate is None:
        return False
    return rates.setdefault(code.upper(), rate) == rate


def _cbr_bulletin(payload: str | bytes) -> tuple[str | None, dict[str, Rate]] | None:
    try:
        root = fromstring(payload, forbid_dtd=True)
    except (ParseError, LookupError, ValueError):
        return None
    if root.tag != "ValCurs":
        return None
    published = root.get("Date")
    rates: dict[str, Rate] = {}
    for entry in root.findall("Valute"):
        fields = {}
        for tag in ("CharCode", "Nominal", "Value"):
            nodes = entry.findall(tag)
            if len(nodes) != 1 or len(nodes[0]):
                return published, {}
            fields[tag] = (nodes[0].text or "").strip()
        if not _add_quote(rates, fields):
            return published, {}
    return published, {} if SUPPORTED_CODES.isdisjoint(rates) else rates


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
    if not rates:
        message = "CBR feed has invalid or missing quotes"
        raise httpx.DecodingError(message, request=response.request)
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
