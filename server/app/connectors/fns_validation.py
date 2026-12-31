# Copyright (c) 2026
"""Restrict FNS failure diagnostics to known fields and browser categories."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from monori.common import JsonValue, decode_json
from monori.server.app.connectors.playwright import PlaywrightError, PlaywrightTimeoutError
from monori.server.app.fns import FNS_TIMEOUT

if TYPE_CHECKING:
    from playwright import sync_api

    from monori.server.app.connectors.diagnostics import Journey

_SMS_MESSAGES = {
    "captcha": "FNS rejected the CAPTCHA. Restart sign-in and complete a new CAPTCHA.",
    "phone": "FNS rejected the phone number. Check the number and sign in again.",
    "rate_limit": "Too many SMS requests. Wait before trying to sign in again.",
    "unknown": "FNS could not start SMS verification. Wait a few minutes and sign in again.",
}
_FIELDS = ("limit", "offset", "dateFrom", "dateTo", "orderBy", "inn", "kktOwner")


_logger = logging.getLogger(__name__)


def _sms_reason(response: sync_api.Response) -> str:
    if response.status == HTTPStatus.TOO_MANY_REQUESTS:
        return "rate_limit"
    if response.status != HTTPStatus.UNPROCESSABLE_ENTITY:
        return "unknown"
    try:
        body = response.json()
    except (PlaywrightError, ValueError, RecursionError):
        return "unknown"
    return _validation_reason(body)


def _validation_reason(body: JsonValue) -> str:
    match body:
        case {"code": "CAPTCHA_INVALID" | "CAPTCHA_EXPIRED"}:
            return "captcha"
        case {"code": "TOO_MANY_REQUESTS"}:
            return "rate_limit"
        case {"detail": [{"loc": ["body", "captcha" | "captchaToken" | "captcha_token"]}]}:
            return "captcha"
        case {"detail": [{"loc": ["body", "phone" | "phoneNumber" | "phone_number"]}]}:
            return "phone"
    return "unknown"


def sms_start_failure(response: sync_api.Response, journey: Journey) -> str:
    """Use only fixed categories for both logs and public sign-in guidance."""
    reason = _sms_reason(response)
    _logger.warning(
        "bank_sync trace_id=%s bank=fns stage=fns_sms_start status=%s reason=%s",
        journey.identity,
        response.status,
        reason,
    )
    return _SMS_MESSAGES[reason]


def skip_detail(error: httpx.HTTPStatusError, journey: Journey, index: int) -> bool:
    """Only a rejected detail is skippable, never a failed token renewal."""
    if (
        journey.last != "fns_fiscal_data"
        or error.response.status_code != HTTPStatus.UNPROCESSABLE_ENTITY
    ):
        return False
    _logger.warning(
        "bank_sync trace_id=%s bank=fns stage=fns_fiscal_data status=422 action=skip index=%d",
        journey.identity,
        index,
    )
    return True


def all_rejected(journey: Journey, attempted: int, skipped: int) -> bool:
    """Summarize distinct rejected lookups and distinguish an empty page from failure."""
    if not skipped:
        return False
    _logger.warning(
        "bank_sync trace_id=%s bank=fns stage=fns_fiscal_data action=%s attempted=%d skipped=%d",
        journey.identity,
        "partial" if skipped < attempted else "all_rejected",
        attempted,
        skipped,
    )
    return skipped == attempted


def log_failure(journey: Journey, error: Exception, status: int | None, login_step: str) -> None:
    """Report terminal errors without provider messages or request data."""
    _logger.warning(
        "bank_sync trace_id=%s bank=fns stage=%s error=%s status=%s%s action=fail",
        journey.identity,
        journey.last,
        type(error).__name__,
        status,
        validation_suffix(error, journey.last, login_step),
    )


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
