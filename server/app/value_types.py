# Copyright (c) 2026
"""Validated date and money types shared by persistence boundaries."""

import json
import re
from datetime import date, datetime
from typing import Annotated

import monori_mfk
from pydantic import AfterValidator, Field

BudgetYear = Annotated[int, Field(ge=1000, le=9999)]
BudgetMonth = Annotated[int, Field(ge=1, le=12)]
MAX_MONEY = 2**53 - 1
Money = Annotated[int, Field(ge=-MAX_MONEY, le=MAX_MONEY)]

DATE_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?)?$"
)
DATE_FORMAT_ERROR = "date must be ISO 8601"
DATE_VALUE_ERROR = "date must be a valid ISO 8601 calendar date"


def validate_transaction_date(value: str) -> str:
    """
    Accept only real calendar dates in the supported ISO representation.

    Check offset minutes explicitly because older Python versions silently
    normalize invalid offsets such as +01:60.
    """
    if not DATE_PATTERN.fullmatch(value):
        raise ValueError(DATE_FORMAT_ERROR)
    if re.search(r"[+-]\d{2}:[6-9]\d$", value):
        raise ValueError(DATE_VALUE_ERROR)
    try:
        if "T" in value:
            datetime.fromisoformat(value)
        else:
            date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(DATE_VALUE_ERROR) from error
    return value


TransactionDate = Annotated[str, AfterValidator(validate_transaction_date)]


def bank_amount(raw: str) -> int | None:
    """Normalize bank typography, then require an exact, browser-safe minor amount."""
    decimal = "".join(raw.split()).replace("\N{MINUS SIGN}", "-").replace(",", ".")
    result = json.loads(monori_mfk.calculate(json.dumps({"decimal": decimal})))
    if "error" in result:
        return None
    amount = int(result["value"])
    return amount if -MAX_MONEY <= amount <= MAX_MONEY else None


def card_from_metadata(text: str) -> str:
    """Accept only an unambiguous masked suffix, never arbitrary four-digit numbers."""
    tails = set(re.findall(r"(?:[*•●]|[·xX]{2,})\s*([0-9]{4})(?!\d)", text))
    return "*" + tails.pop() if len(tails) == 1 else ""
