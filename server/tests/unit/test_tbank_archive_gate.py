# Copyright (c) 2026
"""Gate the bank's own archive responses in ``_bank_json`` before any rows are parsed."""

from collections import Counter
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import pytest

from monori.common import JsonObject
from monori.server.app.connectors import tbank_archive as archive
from monori.server.app.connectors.base import SyncRow
from monori.server.app.connectors.tbank_archive import (
    _IDLE_POLLS,
    _MAX_RESPONSE_BYTES,
    _bank_json,
    _collect,
    _detail,
    _identity,
    _rub_title,
    _Scan,
)
from monori.server.app.sync_protocol import MAX_BATCH_BYTES


class _Response:
    def __init__(
        self,
        *,
        ok: bool = True,
        content_type: str = "application/json",
        body: bytes = b"{}",
    ) -> None:
        self.ok = ok
        self.headers = {"content-type": content_type}
        self._body = body

    def body(self) -> bytes:
        return self._body


class _Request:
    def __init__(
        self,
        url: str,
        resource_type: str = "xhr",
        response: _Response | None = None,
    ) -> None:
        self.url = url
        self.resource_type = resource_type
        self._response = response

    def response(self) -> _Response | None:
        return self._response


def test_accepts_json_from_the_bare_bank_host() -> None:
    request = _Request(
        "https://tbank.ru/api/history",
        response=_Response(body=b'{"resultCode": "OK"}'),
    )
    data = _bank_json(request, Counter())
    assert data == {"resultCode": "OK"}, "the bare tbank.ru host is one of the bank's own domains"


def test_accepts_json_from_www_and_api_hosts() -> None:
    stats: Counter[str] = Counter()
    assert (
        _bank_json(_Request("https://www.tbank.ru/api/v1/history", response=_Response()), stats)
        == {}
    )
    assert (
        _bank_json(
            _Request("https://api.tbank.ru/operation", resource_type="fetch", response=_Response()),
            stats,
        )
        == {}
    )
    assert stats["requests"] == stats["json"] == 2


def test_rejects_every_other_domain_and_scheme() -> None:
    stats: Counter[str] = Counter()
    for url in (
        "https://www.tbank.ru.evil.test/history",
        "https://api.tbank.ru.evil.test/operation",
        "https://www.t-bank.ru/history",
        "http://www.tbank.ru/api/history",
    ):
        assert _bank_json(_Request(url, response=_Response()), stats) is None, url
    assert stats["json"] == 0, "a rejected host must not even be counted as json"


def test_rejects_non_xhr_resources() -> None:
    request = _Request(
        "https://www.tbank.ru/api/history",
        resource_type="document",
        response=_Response(),
    )
    assert _bank_json(request, Counter()) is None


def test_rejects_failed_or_non_json_responses() -> None:
    stats: Counter[str] = Counter()
    broken = _Request("https://www.tbank.ru/api/history", response=_Response(ok=False))
    plain = _Request(
        "https://www.tbank.ru/api/history",
        response=_Response(content_type="text/html", body=b"<html></html>"),
    )
    absent = _Request("https://www.tbank.ru/api/history")
    for request in (broken, plain, absent):
        assert _bank_json(request, stats) is None
    assert stats["requests"] == 3
    assert stats["json"] == 0


def test_history_larger_than_a_sync_batch_is_parsed() -> None:
    body = b'{"payload": [{"operationTime": 1}]}' + b" " * MAX_BATCH_BYTES
    request = _Request("https://www.tbank.ru/api/history", response=_Response(body=body))
    stats: Counter[str] = Counter()
    assert _bank_json(request, stats) == {"payload": [{"operationTime": 1}]}
    assert stats["large_response"] == stats["large_candidates"] == 1
    assert stats["response_limit"] == 0


def test_rejects_an_oversized_body() -> None:
    request = _Request(
        "https://www.tbank.ru/api/history",
        response=_Response(body=b" " * (_MAX_RESPONSE_BYTES + 1)),
    )
    stats: Counter[str] = Counter()
    assert _bank_json(request, stats) is None
    assert stats["requests"] == stats["response_limit"] == 1
    assert stats["json"] == 0


def test_float_amounts_stay_strings_for_the_posting_regex() -> None:
    request = _Request(
        "https://www.tbank.ru/api/history",
        response=_Response(body=b'{"amount": 12.50}'),
    )
    assert _bank_json(request, Counter()) == {"amount": "12.50"}


def test_archive_requires_independent_confirmation_of_alternate_ids() -> None:
    page = Mock()
    row = SyncRow("2024-02-29", -100, "Cafe", "", "", "")
    scan = _Scan()
    for key in ("1", "2", "3"):
        _, ref = _identity(
            {
                "operationTime": int(datetime(2024, 2, 29, tzinfo=UTC).timestamp() * 1000),
                "id": key,
                "operationId": "invalid",
            },
            scan.stats,
            scan.alternate,
        )
        assert ref in scan.alternate
        scan.rows[ref] = row
    assert scan.stats["alternate_id"] == 3
    with (
        patch.object(archive, "sample_detail_refs") as sample,
        patch.object(archive, "check_location"),
    ):
        sample.return_value = scan.alternate | {"unknown"}
        assert _collect(page, "account", scan, lambda: False) == ()
        page.evaluate.assert_not_called()
        sample.return_value = scan.alternate
        page.evaluate.return_value = False
        assert _collect(page, "account", scan, lambda: False) == (row, row, row)
        assert page.evaluate.call_count == _IDLE_POLLS


def test_archive_start_wait_is_interruptible() -> None:
    page = Mock()
    with patch.object(archive, "check_location"):
        assert not _collect(page, "account", _Scan(), lambda: page.wait_for_timeout.called)
    page.wait_for_timeout.assert_called_once_with(250)


def test_archive_titles_require_rubles_and_nonblank_description() -> None:
    rub = {"currency": {"name": "RUB"}}
    assert _rub_title({"description": "Cafe"}, rub) == "Cafe"
    assert _rub_title({"description": " "}, rub) is None
    assert _rub_title({"description": "Cafe"}, {"currency": "EUR"}) is None


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"status": "PENDING"}, "status"),
        ({"description": " "}, "posting"),
        ({"amount": {"value": "2.001", "currency": "RUB"}}, "posting"),
        ({"type": "Unknown"}, "posting"),
    ],
)
def test_archive_rejects_unsettled_or_invalid_postings(overrides: JsonObject, reason: str) -> None:
    item: JsonObject = {
        "account": "fixture",
        "operationId": "123",
        "operationTime": int(datetime(2024, 2, 28, 21, tzinfo=UTC).timestamp() * 1000),
        "status": "OK",
        "type": "Debit",
        "description": "Cafe",
        "amount": {"value": "2.00", "currency": "RUB"},
    }
    stats: Counter[str] = Counter()
    assert _detail(item, "fixture", Counter()) is not None
    assert _detail(item | overrides, "fixture", stats) is None
    assert stats == {"candidates": 1, reason: 1}
