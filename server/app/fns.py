# Copyright (c) 2026
"""Receipt metadata shared by the sync worker and the ledger API."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from monori.common import JsonObject, JsonValue

FNS_SYNC_FAILED = "FNS receipt sync failed. Please try again later."
FNS_TIMEOUT = "FNS sync timed out. Check your connection and try again."
FNS_PROCESSING_FAILED = (
    "Monori could not process an FNS receipt. Try syncing again. "
    "If it fails again, report the issue without sharing receipt details."
)
FNS_SIGN_IN_EXPIRED = "FNS sign-in expired. Start sync and sign in again."
FNS_CONFIRMATION_REQUIRED = "Sign in to FNS manually to confirm this connection."


@dataclass(frozen=True)
class Receipt:
    """Signed electronic payment and unsigned total in kopecks, without buyer or items."""

    key: str
    issued: str
    total: int
    amount: int
    operation: int
    seller: str
    inn: str
    place: str


def _kopecks(value: JsonValue) -> int:
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", text):
        raise ValueError
    return int(Decimal(text) * 100)


def _component(value: JsonValue) -> str:
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,32}", text):
        raise ValueError
    return text


def _text(value: JsonValue) -> str:
    if not isinstance(value, str):
        raise TypeError
    return value


def receipt_from_fiscal(data: JsonObject) -> Receipt:
    """Normalize the FNS fiscal_data response; prices in this API are in rubles."""
    key = ":".join(
        _component(data[k]) for k in ("fiscalDriveNumber", "fiscalDocumentNumber", "fiscalSign")
    )
    op = {"1": 1, "2": 2, "3": 3, "4": 4}[str(data["operationType"])]
    total = _kopecks(data["totalSum"])
    cashless = _kopecks(data["ecashTotalSum"])
    if cashless > total:
        raise ValueError
    return Receipt(
        key=key,
        issued=datetime.fromisoformat(_text(data["dateTime"])).isoformat(),
        total=total,
        amount=-cashless if op in (1, 4) else cashless,
        operation=op,
        seller=_text(data.get("user", "")),
        inn=_text(data.get("userInn", "")),
        place=_text(data.get("retailPlace", "")),
    )
