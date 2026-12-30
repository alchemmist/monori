# Copyright (c) 2026
"""Restrict FNS failure diagnostics to known fields and browser categories."""

from http import HTTPStatus

import httpx

from monori.common import decode_json
from monori.server.app.connectors.playwright import PlaywrightError, PlaywrightTimeoutError
from monori.server.app.fns import FNS_TIMEOUT

_FIELDS = ("limit", "offset", "dateFrom", "dateTo", "orderBy", "inn", "kktOwner")


def service_error(status: int | None) -> str:
    """Map provider failures without revealing response contents."""
    if status in {HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT}:
        return FNS_TIMEOUT
    return "FNS is unavailable. Try syncing again later."


def browser_failure(error: Exception) -> str:
    """Classify browser failures without exposing provider or user data."""
    return "timeout" if isinstance(error, PlaywrightTimeoutError) else "browser_error"


def _login_category(error: Exception) -> str:
    category = browser_failure(error)
    if category != "timeout" and "net::ERR_" in str(error):
        return "network"
    return category


def validation_suffix(error: Exception, stage: str | None, login_step: str = "launch") -> str:
    """Label browser login errors and rejected receipt filters without logging raw input."""
    if stage == "login" and isinstance(error, PlaywrightError):
        return f" step={login_step} category={_login_category(error)}"
    if stage != "fns_receipts" or not isinstance(error, httpx.HTTPStatusError):
        return ""
    if error.response.status_code != HTTPStatus.UNPROCESSABLE_ENTITY:
        return ""
    try:
        body = decode_json(error.response.content)
    except (ValueError, RecursionError):
        return " field=unknown"
    match body:
        case {"detail": list(details)}:
            for detail in details:
                match detail:
                    case {"loc": ["body", str(field)]} if field in _FIELDS:
                        return f" field={field}"
    return " field=unknown"
