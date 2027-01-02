# Copyright (c) 2026
"""
Pin the wire contracts of the workbook import pipeline helpers.

Every assertion is an exact-value comparison so that each mutated construct —
dropped response fields, off-by-one counters, reordered slots, distorted pass
through arguments — produces an observable difference.
"""

import asyncio
import dataclasses

import pytest
from fastapi import HTTPException

from monori.server.app.importer import ImportRow
from monori.server.app.routers import imports as imports_mod
from monori.server.app.routers.imports import (
    _account_slots,
    _preview_workbook,
    _read_workbook_upload,
    _serialize_import_row,
    _workbook_preview_summary,
)
from monori.server.app.routers.imports_models import WorkbookPreviewResponse
from monori.server.app.workbook.models import ParsedWorkbook, WorkbookTransaction
from monori.server.app.workbook.sheet_values import DEFAULT_CURRENCY


class _Upload:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    async def read(self) -> bytes:
        return self.payload


def test_read_workbook_upload_passes_bytes_and_refuses_empty_uploads() -> None:
    assert asyncio.run(_read_workbook_upload(_Upload(b"sheet-bytes"))) == b"sheet-bytes"
    with pytest.raises(HTTPException) as err:
        asyncio.run(_read_workbook_upload(_Upload(b"")))
    assert err.value.status_code == 400
    assert err.value.detail == "empty upload"


def test_serialize_import_row_carries_every_field_and_masks_the_card() -> None:
    row = ImportRow(
        date="2025-06-01",
        amount=-1500,
        description="coffee",
        bank_category="Food",
        mcc="5411",
        card="12345678",
        account_id=4,
        category_id=9,
        duplicate=True,
        hash="deadbeef",
        currency="RUB",
        comment="imported twice",
    )
    response = _serialize_import_row(row)
    assert dataclasses.asdict(response) == {
        "date": "2025-06-01",
        "amount": -1500,
        "description": "coffee",
        "bank_category": "Food",
        "mcc": "5411",
        "card": "*5678",
        "currency": "RUB",
        "duplicate": True,
        "hash": "deadbeef",
        "comment": "imported twice",
        "predicted_category_id": 9,
        "account_id": 4,
        "category_id": 9,
    }


def _tx(date: str, marker: str, currency: str | None = None) -> WorkbookTransaction:
    return WorkbookTransaction(
        date=date,
        amount=-100,
        description="d",
        currency=currency or "",
        marker=marker,
    )


def test_account_slots_accumulate_counts_and_come_out_sorted() -> None:
    slots = _account_slots(
        [
            _tx("2025-01-05", "1234"),
            _tx("2025-02-05", "1234"),
            _tx("2025-03-05", "1234"),
            _tx("2025-01-06", ""),
            _tx("2025-02-06", "9999", currency="USD"),
        ]
    )
    assert [(slot.key, slot.marker, slot.currency, slot.transactions) for slot in slots] == [
        ("RUB:", "", DEFAULT_CURRENCY, 1),
        ("RUB:1234", "1234", DEFAULT_CURRENCY, 3),
        ("USD:9999", "9999", "USD", 1),
    ]


def _parsed_workbook() -> ParsedWorkbook:
    return ParsedWorkbook(
        groups=[],
        categories=[],
        transactions=[
            _tx("2024-11-03", "1111"),
            _tx("2025-02-03", "1111"),
            _tx("2025-07-03", "2222", currency="USD"),
        ],
        budgets=[],
        warnings=["one warning"],
        errors=[],
    )


def test_workbook_preview_summary_reports_every_counter_verbatim() -> None:
    response = _workbook_preview_summary(_parsed_workbook(), conflicts=2)
    assert dataclasses.asdict(response) == {
        "groups": 0,
        "categories": 0,
        "transactions": 3,
        "transactions_by_year": {"2024": 1, "2025": 2},
        "budget_cells": 0,
        "account_slots": [
            {
                "key": "RUB:1111",
                "marker": "1111",
                "currency": "RUB",
                "transactions": 2,
            },
            {"key": "USD:2222", "marker": "2222", "currency": "USD", "transactions": 1},
        ],
        "warnings": ["one warning"],
        "errors": [],
        "budget_conflicts": 2,
    }
    assert isinstance(response, WorkbookPreviewResponse)


def test_workbook_preview_summary_default_conflicts_is_zero() -> None:
    response = _workbook_preview_summary(_parsed_workbook())
    assert response.budget_conflicts == 0


def test_preview_workbook_pairs_the_parse_with_conflicts_and_the_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed = _parsed_workbook()
    closed: list[bool] = []

    class ConnStub:
        def close(self) -> None:
            closed.append(True)

    conn = ConnStub()
    calls: list[tuple[str, object, int | bytes | ParsedWorkbook | WorkbookPreviewResponse]] = []

    def _parse(data: bytes) -> ParsedWorkbook:
        calls.append(("parse", data))
        return parsed

    def _budget_conflicts(c: ConnStub, uid: int, budgets: object) -> int:
        calls.append(("conflicts", c, uid, budgets))
        return 5

    def _summary(p: ParsedWorkbook, conflicts: int) -> WorkbookPreviewResponse:
        calls.append(("summary", p, conflicts))
        return _workbook_preview_summary(parsed)

    monkeypatch.setattr(imports_mod, "_parse_or_400", _parse)
    monkeypatch.setattr(imports_mod, "_connection", lambda: conn)
    monkeypatch.setattr(imports_mod, "budget_conflicts", _budget_conflicts)
    monkeypatch.setattr(imports_mod, "_workbook_preview_summary", _summary)

    result = _preview_workbook(b"workbook-data", 42)
    assert result.budget_conflicts == 0
    assert [call[0] for call in calls] == ["parse", "conflicts", "summary"]
    assert calls[0][1] == b"workbook-data"
    assert calls[1][1:] == (conn, 42, parsed.budgets)
    assert calls[2][1:] == (parsed, 5)
    assert closed == [True]
