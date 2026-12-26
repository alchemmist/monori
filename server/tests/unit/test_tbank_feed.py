# Copyright (c) 2026
"""
Exercise feed drift, account boundaries and untrusted navigation data.
"""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from monori.server.app.connectors import tbank_feed
from monori.server.app.connectors.bank_links import detail_url, operation_ref
from monori.server.app.connectors.base import PublicConnectorError
from monori.server.app.connectors.periods import PullPlan, SyncPeriod
from monori.server.app.connectors.tbank_feed import (
    READ,
    SCROLL,
    _detail_ref,
    _Entry,
    _read_view,
    _resolve_view,
    _timestamp,
    read_feed,
)
from monori.server.app.connectors.tbank_playwright import (
    TBankPlaywrightConnector,
    range_pilot_capabilities,
)

STAMP = int(datetime(2024, 2, 29, tzinfo=UTC).timestamp() * 1000)
URL = "https://www.tbank.ru/mybank/operations/?account=fixture"


def _item(key: str = "1") -> dict[str, str]:
    return {
        "href": f"/mybank/operations/{key}",
        "key": key,
        "stamp": "2024-02-28T22:00:00Z",
        "title": "Cafe",
        "amount": "-1 234,56 ₽",
        "category": "Food",
        "mcc": "5411",
        "card": "1234",
        "status": "OK",
    }


def _page(*views: list[dict[str, str]]) -> MagicMock:
    page = MagicMock()
    page.url = URL
    iterator = iter(views)
    page.evaluate.side_effect = lambda js: next(iterator, views[-1]) if js == READ else None
    return page


def test_slow_initial_render_does_not_consume_scroll_budget() -> None:
    page = _page(*([[]] * 12), [_item()], [_item(), _item("2")])
    assert [row.bank_operation for row in read_feed(page, None, URL)] == ["tbank:1", "tbank:2"]
    page.expect_download.assert_not_called()


def test_empty_view_times_out_without_claiming_coverage() -> None:
    page = _page([])
    with pytest.raises(PublicConnectorError, match="no recognizable operations"):
        read_feed(page, None, URL)
    assert page.wait_for_timeout.call_count == 38


def test_amount_and_moscow_time() -> None:
    page = _page([], [_item(), _item("2") | {"status": "declined"}])
    (row,) = read_feed(page, None, URL)
    assert (row.date, row.amount, row.description, row.bank_operation) == (
        "2024-02-29T01:00:00",
        -123456,
        "Cafe",
        "tbank:1",
    )
    page.expect_download.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [_item(), _item()],
        [_item("2")],
        [_item() | {"amount": "+1 ₽"}],
        [_item() | {"amount": "100 USD"}],
        [_item() | {"amount": "+90 071 992 547 409,92 ₽"}],
        [_item() | {"key": "3"}],
        [_item() | {"stamp": ""}],
    ],
)
def test_reject_ambiguous_feed(bad: list[dict[str, str]]) -> None:
    page = _page([_item()], bad) if bad else _page([])
    with pytest.raises(PublicConnectorError):
        read_feed(page, None, URL)


def test_account_change() -> None:
    page = _page([_item()])
    page.url = URL + "2"
    with pytest.raises(PublicConnectorError):
        read_feed(page, None, URL)
    page.evaluate.assert_not_called()


@pytest.mark.parametrize(
    "value",
    [
        "#popup",
        "//evil.invalid/mybank/operations/1",
        "https://www.tbank.ru.evil.invalid/mybank/operations/1",
        "/mybank/operations/1?session=secret",
        "/mybank/operations/1#secret",
        "/mybank/operations/../other",
    ],
)
def test_reject_links(value: str) -> None:
    assert operation_ref("tbank", value) is None


def test_default_links() -> None:
    assert detail_url("tbank:1") == "https://www.tbank.ru/mybank/operations/1"
    assert read_feed(_page([_item()]), None, URL)[0].bank_operation == "tbank:1"
    assert detail_url("unknown:1") is None
    assert detail_url("tbank:1?session=secret") is None


@pytest.mark.parametrize(
    ("heading", "days"), [("Сегодня", 0), ("Вчера, вторник", 1), ("31 декабря, вторник", 1)]
)
def test_group_headings(heading: str, days: int) -> None:
    today = date(2025, 1, 1)
    assert _timestamp(heading, today, today).date() == today - timedelta(days=days)


def test_unrecognized_links_only_anchor_overlapping_views() -> None:
    item = _item() | {
        "href": "https://www.tbank.ru/mybank/operations/feed/?operationId=1",
        "key": "",
        "stamp": "29 февраля 2024",
    }
    (row,) = read_feed(_page([item]), None, URL)
    assert row.date == "2024-02-29T00:00:00"
    assert row.bank_operation is None


def test_pay_query_is_canonical() -> None:
    ref = operation_ref("yandex_pay", "/my/history?filterId=test&modal=a:b%2fc%2b=")
    assert (
        detail_url(ref) == "https://bank.yandex.ru/my/history?filterId=test&modal=a%3Ab%2Fc%2B%3D"
    )
    assert operation_ref("yandex_pay", "/my/history?filterId=test&modal=detail%3A%2F%2Fx") is None


def test_detail_waits_for_both_parameters_and_restores_scope() -> None:
    page = MagicMock()
    page.url = URL
    page.evaluate.return_value = "anonymous:detail:0"
    urls = iter(
        [URL] * 11 + [URL + "&operationId=1", URL + f"&operationId=1&operationTime={STAMP}"]
    )

    def tick(_ms: int) -> None:
        page.url = next(urls, page.url)

    page.wait_for_timeout.side_effect = tick
    page.keyboard.press.side_effect = lambda _key: setattr(page, "url", URL)
    assert _detail_ref(page, "anonymous:detail:0") == f"tbank:detail:1:{STAMP}"
    page.keyboard.press.assert_called_once_with("Escape")


def test_missing_detail_does_not_bleed_into_next_click() -> None:
    page = MagicMock()
    page.url = URL
    page.evaluate.return_value = "anonymous:detail:0"
    with pytest.raises(PublicConnectorError):
        _detail_ref(page, "anonymous:detail:0")
    page.keyboard.press.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "filterId=a&modal=b#x",
        "filterId=a&modal=b&session=x",
        "filterId=..&modal=b",
        "filterId=a&modal=b+c",
        "filterId=a&modal=%252F",
    ],
)
def test_invalid_pay_history(query: str) -> None:
    assert operation_ref("yandex_pay", "/my/history?" + query) is None


@pytest.mark.parametrize(
    "destination",
    [
        "https://example.org/",
        URL + "2",
        URL + "&operationId=1&operationTime=x",
        URL + f"&operationId=1&operationTime={STAMP}",
    ],
)
def test_reject_unsafe_or_unclosed_detail(destination: str) -> None:
    page = MagicMock()
    page.url = URL
    page.evaluate.return_value = "anonymous:detail:0"
    page.wait_for_timeout.side_effect = lambda _ms: setattr(page, "url", destination)
    with pytest.raises(PublicConnectorError):
        _detail_ref(page, "anonymous:detail:0")


def test_reject_changed_row_before_click() -> None:
    page = MagicMock()
    page.url = URL
    page.evaluate.return_value = None
    with pytest.raises(PublicConnectorError):
        _detail_ref(page, "anonymous:detail:0")
    page.wait_for_timeout.assert_not_called()


def test_dom_modes_never_download(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    caps = range_pilot_capabilities()
    assert caps is not None
    day = date(2024, 2, 29)
    plan = PullPlan.resolve(SyncPeriod(start=day, end=day), datetime(2024, 3, 1, tzinfo=UTC), caps)
    connector = TBankPlaywrightConnector({}, account_ref="fixture")
    page = _page([_item()])
    page.query_selector.return_value = None
    page.url = connector.operations_url()
    assert connector.download_and_parse(page, None)[0].bank_operation == "tbank:1"
    page.url = connector.operations_url(plan)
    assert connector.download_period(page, plan).rows[0].bank_operation == "tbank:1"
    page.expect_download.assert_not_called()
    anon = _item() | {"href": "", "key": "anonymous:detail:0"}
    view = _read_view(_page([anon, anon | {"key": "anonymous:detail:1"}]), day, day)
    with pytest.raises(PublicConnectorError, match="time limit"):
        _resolve_view(page, view, plan, 0)
    monkeypatch.setattr(tbank_feed, "_detail_ref", lambda _page, _key: f"tbank:detail:99:{STAMP}")
    page.url = URL
    assert read_feed(_page([anon]), None, URL)[0].bank_operation == f"tbank:detail:99:{STAMP}"
    with pytest.raises(PublicConnectorError):
        _resolve_view(page, view, plan, float("inf"))
    resolved = _resolve_view(
        page, {"anonymous:detail:0": view["anonymous:detail:0"]}, plan, float("inf")
    )
    assert (
        detail_url(resolved[f"detail:99:{STAMP}"].bank_operation)
        == f"https://www.tbank.ru/mybank/operations/?operationId=99&operationTime={STAMP}"
    )


def test_local_iso_time_does_not_shift() -> None:
    day = date(2024, 2, 29)
    assert _timestamp("2024-02-29T23:15:00", day, day).isoformat() == "2024-02-29T23:15:00"


def test_unchanged_views_while_scrolling_do_not_exhaust_idle_budget() -> None:
    page = MagicMock()
    page.url = URL
    advances = 0

    def evaluate(script: str) -> bool | list[dict[str, str]]:
        nonlocal advances
        if script == SCROLL:
            advances += 1
            return advances <= 7
        assert script == READ
        return [_item()] if advances < 7 else [_item(), _item("2") | {"title": "Market"}]

    page.evaluate.side_effect = evaluate
    assert [row.description for row in read_feed(page, None, URL)] == ["Cafe", "Market"]
    assert advances < tbank_feed.MAX_VIEWS


def test_feed_can_recover_the_operation_key_but_not_an_ambiguous_amount() -> None:
    today = date(2024, 2, 29)
    fields = _item("123") | {"key": "", "amount": "+5 RUB"}
    key, row = _Entry(**fields).parse(today, today)
    assert key == "123"
    assert row.amount == 500
    for patch in ({"title": ""}, {"amount": "+5.001 RUB"}, {"amount": "+90071992547409.92 RUB"}):
        with pytest.raises(PublicConnectorError) as error:
            _Entry(**(fields | patch)).parse(today, today)
        assert str(error.value) == tbank_feed.ERROR


def test_masked_card_in_operation_subtitle() -> None:
    page = _page([_item() | {"card": "", "category": "Visa •• 0012"}])
    assert read_feed(page, None, URL)[0].card == "*0012"


def test_feed_detail_with_explicit_key_and_reversed_query() -> None:
    href = f"/mybank/operations/feed/?operationTime={STAMP}&operationId=1"
    (row,) = read_feed(_page([_item() | {"href": href}]), None, URL)
    assert row.bank_operation == f"tbank:detail:1:{STAMP}"
    assert operation_ref("tbank", href + "&session=x") is None
    assert operation_ref("tbank", "https://other.invalid" + href) is None


def test_relative_pay_modal() -> None:
    assert (
        operation_ref("yandex_pay", "?modal=detail%3A123&filterId=card")
        == "yandex_pay:history:card:detail:123"
    )


def test_detail_timestamp_controls_period_before_filtering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_TBANK_RANGE_PILOT", "1")
    caps = range_pilot_capabilities()
    assert caps is not None
    stamp = STAMP + 20 * 3600000 + 59999
    ref = f"tbank:detail:99:{stamp}"
    monkeypatch.setattr(tbank_feed, "_detail_ref", lambda _page, _key: ref)
    item = _item() | {"stamp": "2024-03-01T00:00:00", "href": "", "key": "anonymous:detail:0"}
    for day in (date(2024, 2, 29), date(2024, 3, 1)):
        plan = PullPlan.resolve(
            SyncPeriod(start=day, end=day), datetime(2024, 3, 2, tzinfo=UTC), caps
        )
        rows = read_feed(_page([item]), plan, URL)
        assert [row.date for row in rows] == (["2024-02-29T23:00:59"] if day.day == 29 else [])
    href = f"?operationId=99&operationTime={stamp}"
    direct = item | {"href": href, "key": "99"}
    assert read_feed(_page([direct]), None, URL)[0].date == "2024-02-29T23:00:59"
