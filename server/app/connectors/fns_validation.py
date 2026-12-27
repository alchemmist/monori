# Copyright (c) 2026
"""Expose only known receipt filter names from provider validation errors."""

from http import HTTPStatus

import httpx

from monori.common import decode_json

_FIELDS = ("limit", "offset", "dateFrom", "dateTo", "orderBy", "inn", "kktOwner")


def validation_suffix(error: Exception, stage: str | None) -> str:
    """Append a safe field label only for rejected receipt list requests."""
    if stage != "fns_receipts" or not isinstance(error, httpx.HTTPStatusError):
        return ""
    if error.response.status_code != HTTPStatus.UNPROCESSABLE_ENTITY:
        return ""
    try:
        body = decode_json(error.response.content)
    except (ValueError, RecursionError):
        return " field=unknown"
    match body:
        case {"detail": [{"loc": ["body", str(field)]}, *_]} if field in _FIELDS:
            return f" field={field}"
    return " field=unknown"
