# Copyright (c) 2026
"""Check FNS receipt date selection and pagination."""

from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from monori.common import decode_json
from monori.server.app.connectors.base import (
    ConnectorError,
    PublicConnectorError,
)
from monori.server.app.connectors.fns import FnsConnector
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.tests.fns_responses import _CREDENTIALS, _FISCAL, _SESSION, _responses


def test_open_history_is_rejected_before_contacting_fns(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _responses(monkeypatch)
    caps = replace(FnsConnector.capabilities, history="verified_end")
    monkeypatch.setattr(FnsConnector, "capabilities", caps)
    plan = PullPlan.resolve("all_available", datetime.now(UTC), caps)
    with pytest.raises(ConnectorError, match="FNS receipt sync failed"):
        FnsConnector({}, _SESSION).sync_receipts(plan)
    assert not requests


def test_manual_period_covers_both_days_across_overlapping_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(
        monkeypatch,
        {"receipts": [{"key": "early"}, {"key": "a"}], "hasMore": True},
        {**_FISCAL, "fiscalSign": "1", "dateTime": "2018-03-31T23:59:59"},
        {**_FISCAL, "fiscalSign": "2", "dateTime": "2018-04-01T00:00:00"},
        {"receipts": [{"key": "a"}, {"key": "b"}], "hasMore": True},
        {**_FISCAL, "fiscalSign": "3", "dateTime": "2018-04-02T23:59:59"},
        {"receipts": [{"key": "late"}], "hasMore": False},
        {**_FISCAL, "fiscalSign": "4", "dateTime": "2018-04-03T00:00:00"},
    )
    period = SyncPeriod(start=date(2018, 4, 1), end=date(2018, 4, 2))
    plan = PullPlan.resolve(period, datetime.now(UTC), FnsConnector.capabilities)
    result = FnsConnector(_CREDENTIALS, _SESSION).sync_receipts(plan)
    assert result.receipts is not None
    assert [r.key for r in result.receipts] == ["100:12:2", "100:12:3"]
    pages = [decode_json(r.content) for r in requests if r.url.path.endswith("/receipt")]
    assert pages == [
        {
            "dateFrom": "2018-04-01",
            "dateTo": "2018-04-02",
            "orderBy": "CREATED_DATE:ASC",
            "inn": None,
            "kktOwner": None,
            "limit": 10,
            "offset": offset,
        }
        for offset in (0, 2, 4)
    ]


def test_paginated_initial_window_deduplicates_before_and_after_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(
        monkeypatch,
        {"receipts": [{"key": "a"}, {"key": "a"}], "hasMore": True},
        _FISCAL,
        {"receipts": [{"key": "b"}, {"key": "c"}], "hasMore": False},
        _FISCAL,
        {**_FISCAL, "fiscalSign": "14"},
    )
    result = FnsConnector(_CREDENTIALS, _SESSION).sync()
    assert result.session == _SESSION
    assert result.rows == []
    assert result.receipts is not None
    assert [r.key for r in result.receipts] == ["100:12:13", "100:12:14"]
    assert result.receipts[0].amount == -1000
    first, second = [decode_json(r.content) for r in requests if r.url.path.endswith("/receipt")]
    assert isinstance(first, dict)
    assert first["offset"] == 0
    start = date.fromisoformat(str(first["dateFrom"]))
    assert (date.fromisoformat(str(first["dateTo"])) - start).days == 29
    assert second == {**first, "offset": 2}
    assert [decode_json(r.content) for r in requests if r.url.path.endswith("/fiscal_data")] == [
        {"key": "a"},
        {"key": "b"},
        {"key": "c"},
    ]


def test_detail_rejection_keeps_other_pages_and_logs_safe_context(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _responses(
        monkeypatch,
        {"receipts": [{"key": "a"}, {"key": "private-key"}], "hasMore": True},
        _FISCAL,
        422,
        {"receipts": [{"key": "private-key"}, {"key": "b"}], "hasMore": False},
        {**_FISCAL, "fiscalSign": "14"},
    )
    result = FnsConnector(_CREDENTIALS, _SESSION).sync()
    assert result.receipts is not None
    assert [r.key for r in result.receipts] == ["100:12:13", "100:12:14"]
    assert "stage=fns_fiscal_data status=422 action=skip index=2" in caplog.text
    assert "action=partial attempted=3 skipped=1" in caplog.text
    assert "private-key" not in caplog.text
    assert "private provider error" not in caplog.text


@pytest.mark.parametrize("status", [422, 429, 503])
def test_no_success_when_all_details_fail(
    monkeypatch: pytest.MonkeyPatch, status: int, caplog: pytest.LogCaptureFixture
) -> None:
    _responses(monkeypatch, {"receipts": [{"key": "a"}], "hasMore": False}, status)
    with pytest.raises(PublicConnectorError):
        FnsConnector(_CREDENTIALS, _SESSION).sync()
    assert f"status={status} action=fail" in caplog.text
    assert ("action=skip" in caplog.text) == (status == 422)


def test_cancelled_and_invalid_period_sync_do_not_contact_fns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _responses(monkeypatch)
    connector = FnsConnector({}, _SESSION)
    connector.close()
    with pytest.raises(ConnectorError, match="FNS receipt sync failed"):
        connector.sync()
    caps = replace(FnsConnector.capabilities, timezone=ZoneInfo("UTC"))
    plan = PullPlan.resolve("last_month", datetime.now(UTC), caps)
    with pytest.raises(PublicConnectorError, match="FNS sync settings differ"):
        FnsConnector({}, _SESSION).sync_receipts(plan)
    assert not requests
