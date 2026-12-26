# Copyright (c) 2026
"""Offline replay of a recycled Yandex Pay history across the public API."""

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from threading import Event
from typing import Self
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from monori.server.app import sync_service
from monori.server.app.connectors import playwright, yandex_pay
from monori.server.app.connectors.base import ConnectorChallenge
from monori.server.app.connectors.preview import preview_key
from monori.server.app.connectors.yandex_pay import YandexPayConnector, history_pilot_capabilities
from monori.server.app.routers import connections, manual_sync
from monori.server.app.sync_runner import LocalRunner, RemoteRunner
from monori.server.tests.conftest import Api, login_as
from monori.server.tests.sync_worker import remote_runner

WEEK = {"period": {"kind": "custom", "start": "2024-02-29", "end": "2024-03-06"}}


@pytest.fixture
def cid(
    request: pytest.FixtureRequest, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> int:
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setenv("MONORI_YANDEX_HISTORY_PILOT", "1")
    monkeypatch.delenv("MONORI_CONNECTOR_DEBUG", raising=False)
    monkeypatch.delenv("MONORI_CONNECTOR_HEADED", raising=False)
    monkeypatch.setattr(YandexPayConnector, "capabilities", history_pilot_capabilities())
    created = client.post(
        "/api/connections",
        json={
            "bank": getattr(request, "param", "yandex_pay"),
            "kind": "playwright",
            "credentials": {"phone": "+70000000000", "password": "test"},
        },
    )
    identity = int(created.json()["id"])
    account = api.default_account()
    assert (
        client.patch(f"/api/accounts/{account}", json={"connectionId": identity}).status_code == 200
    )
    return identity


@pytest.fixture(params=["local", "remote"])
def pay_runner(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = remote_runner() if request.param == "remote" else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)


@pytest.mark.usefixtures("pay_runner")
@pytest.mark.parametrize("cid", ["yandex_pay", "split"], indirect=True)
def test_week_replay_across_recycled_views(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = MagicMock()
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    latest = [{"name": "fixture", "value": "after-history"}]
    context.cookies.side_effect = [[{"name": "fixture", "value": "login"}], latest] * 2
    page = MagicMock()
    context.pages = [page]
    page.url = YandexPayConnector.HISTORY_URL
    page.locator.return_value.count.return_value = 0
    page.evaluate.return_value = True
    fixtures = Path(__file__).parents[1] / "fixtures"
    pages = [
        (fixtures / f"yandex_pay_week_{part}.html")
        .read_text()
        .replace("#credit", "/my/history?filterId=pay-card_1&amp;modal=detail%3Aabc%2F123")
        .replace("#another", "/my/history?filterId=pay-card_1&amp;modal=detail%3Aabc%2F124")
        for part in ("start", "end")
    ]
    page.content.side_effect = pages + [part.replace("abc%2F", "xyz%2F") for part in pages]
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    for counts in [(3, 0), (0, 3)]:
        response = client.post(f"/api/connections/{cid}/sync", json=WEEK)
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["inserted"], body["skipped"]) == counts
        assert body["periods"][0]["outcome"] == "partial"
        assert "#edge" not in response.text
        assert "profile" not in response.text
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    refresh = client.post(f"/api/connections/{cid}/sync", json={"period": {"kind": "incremental"}})
    assert refresh.status_code == 409
    assert refresh.json()["detail"]["accountIds"] == [api.default_account()]
    context.add_cookies.assert_called_once_with(latest)
    assert page.content.call_count == 4
    assert sorted(tx.amount for tx in api.snapshot().transactions) == [-200, -200, 500]
    assert api.snapshot().connections[0].last_sync is None
    assert [tx.amount for tx in api.snapshot().transactions if tx.bank_url is None] == [-200]
    assert sorted(tx.bank_url for tx in api.snapshot().transactions if tx.bank_url) == [
        "https://bank.yandex.ru/my/history?filterId=pay-card_1&modal=detail%3Aabc%2F123",
        "https://bank.yandex.ru/my/history?filterId=pay-card_1&modal=detail%3Aabc%2F124",
    ]


def test_ambiguous_pay_card_target_is_rejected(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = MagicMock()
    monkeypatch.setattr(connections, "get_runner", lambda: worker)
    second = api.account("Other")
    assert client.patch(f"/api/accounts/{second}", json={"connectionId": cid}).status_code == 200
    response = client.post(f"/api/connections/{cid}/sync", json=WEEK)
    assert response.status_code == 409
    worker.start.assert_not_called()


@pytest.mark.usefixtures("cid")
def test_calendar_requires_both_flags(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def bank() -> dict[str, dict[str, str]]:
        options = client.get("/api/connections/available").json()
        return next(item for item in options if item["bank"] == "yandex_pay")

    monkeypatch.delenv("MONORI_VERIFIED_REFRESH", raising=False)
    monkeypatch.setenv("MONORI_SYNC_ARCHIVE", "1")
    options = {item["bank"]: item for item in client.get("/api/connections/available").json()}
    assert options["split"]["manualPeriods"] == options["yandex_pay"]["manualPeriods"]
    assert "archiveSync" not in bank()
    assert "verifiedRefresh" not in bank()
    monkeypatch.setenv("MONORI_VERIFIED_REFRESH", "1")
    assert bank()["verifiedRefresh"] is True
    monkeypatch.delenv("MONORI_SYNC_BACKGROUND", raising=False)
    assert "backgroundSync" not in bank()
    monkeypatch.setenv("MONORI_SYNC_BACKGROUND", "1")
    assert bank()["backgroundSync"] is True
    dates = bank()["manualPeriods"]
    assert dates["timezone"] == "Europe/Moscow"
    assert dates["last_month"] <= dates["last_month_end"] < dates["this_month"] <= dates["today"]
    monkeypatch.delenv("MONORI_MANUAL_PERIODS")
    assert "backgroundSync" not in bank()
    assert "manualPeriods" not in bank()
    assert "verifiedRefresh" not in bank()
    monkeypatch.setenv("MONORI_MANUAL_PERIODS", "1")
    monkeypatch.setattr(YandexPayConnector, "capabilities", None)
    assert "manualPeriods" not in bank()


@pytest.mark.usefixtures("pay_runner")
def test_history_opens_while_answer_is_pending(
    cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The third challenge disappears before the user submits it; never retype it."""
    clock = MagicMock()
    clock.now.return_value = datetime(2026, 12, 15, 12, tzinfo=UTC)
    monkeypatch.setattr(manual_sync, "datetime", clock)
    monkeypatch.setattr(yandex_pay, "datetime", clock)
    factory = MagicMock()
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    context.cookies.return_value = []
    page = MagicMock()
    context.pages = [page]
    page.url = "https://bank.yandex.ru/_pay/login"
    page.get_by_text.return_value.count.return_value = 0
    code = MagicMock()
    page.locator.return_value.count.return_value = 0
    page.locator.side_effect = lambda selector: (
        code if "inputmode='numeric'" in selector else page.locator.return_value
    )
    code.count.return_value = 1
    page.evaluate.return_value = True
    page.content.return_value = (
        '<main><h3>December 15, 2026</h3><a aria-haspopup="true"><p>Shop</p><p>-2 ₽</p></a>'
        '<h3>November 30, 2025</h3><a aria-haspopup="true"><p>Old</p><p>-4 ₽</p></a></main>'
    )
    path = f"/api/connections/{cid}"
    period = {"kind": "custom", "start": "2025-12-01", "end": "2026-12-15"}
    response = client.post(path + "/sync", json={"period": period})
    for index in range(3):
        assert response.status_code == 200
        if index == 2:
            page.url = YandexPayConnector.HISTORY_URL
            code.count.return_value = 0
            code.first.element_handle.return_value.click.side_effect = (
                playwright.PlaywrightTimeoutError("private browser details")
            )
        response = client.post(
            path + "/sms", json={"challengeId": response.json()["challengeId"], "code": "0000"}
        )
    assert response.status_code == 200, response.text
    assert response.json()["periods"][0]["outcome"] == "partial"
    assert page.keyboard.type.call_count == 2
    assert code.first.element_handle.return_value.click.call_count == 2
    assert [tx.amount for tx in api.snapshot().transactions] == [-200]


@pytest.mark.usefixtures("pay_runner")
@pytest.mark.parametrize("recognized", [False, True])
def test_pay_session_survives_login_failure(
    cid: int,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    recognized: bool,
) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error.monori")
    factory = MagicMock()
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    cookies = [{"name": "fixture", "value": "private-session"}]
    context.cookies.return_value = cookies
    page = MagicMock()
    context.pages = [page]
    page.url = "https://bank.yandex.ru/_pay/login" if recognized else "https://passport.yandex.ru/"
    page.get_by_text.return_value.count.return_value = 0
    code = MagicMock()
    code.first.element_handle.return_value.get_attribute.return_value = None
    page.locator.return_value.count.return_value = 0
    page.locator.side_effect = lambda selector: (
        code if "one-time-code']:visible" in selector else page.locator.return_value
    )
    code.count.return_value = 1
    page.keyboard.type.side_effect = lambda _: setattr(code.count, "return_value", 0)
    path = f"/api/connections/{cid}"
    question = client.post(path + "/sync", json=WEEK)
    assert question.json()["challenge"]["codeLength"] == (4 if recognized else 6)
    assert "private-session" not in question.text
    assert context.cookies.call_count == int(recognized)
    failed = client.post(
        path + "/sms", json={"challengeId": question.json()["challengeId"], "code": "0000"}
    )
    assert failed.status_code == 502
    assert failed.json() == {"detail": yandex_pay.LOGIN_FAILED}
    assert context.cookies.call_count == 1
    page.url = YandexPayConnector.HISTORY_URL
    page.evaluate.return_value = True
    fixtures = Path(__file__).parents[1] / "fixtures"
    page.content.side_effect = [
        (fixtures / f"yandex_pay_week_{part}.html").read_text() for part in ("start", "end")
    ]
    retry = client.post(path + "/sync", json=WEEK)
    assert retry.status_code == 200
    assert retry.json()["inserted"] == 3
    assert "private-session" not in retry.text
    context.add_cookies.assert_called_once_with(cookies)
    events = [message for message in caplog.messages if message.startswith("bank_sync ")]
    assert all(
        re.fullmatch(
            r"bank_sync trace_id=[0-9a-f]{32} bank=yandex_pay stage=[a-z_]+ elapsed_ms=[0-9]+",
            message,
        )
        for message in events
    )
    assert "private-session" not in caplog.text
    stages = [message.split(" stage=")[1].split()[0] for message in events]
    assert stages == [
        "launch",
        "login",
        *(["pay", "checkpoint"] if recognized else []),
        "confirmation",
        "answer",
        *([] if recognized else ["checkpoint"]),
        "pay_typed",
        *(["pay_idle", "pay_reopen"] if recognized else ["pay_offsite"]),
        "login_exhausted",
        "save",
        "failed",
        "launch",
        "restore",
        "login",
        "checkpoint",
        "history",
        "feed_nested_scroll",
        "checkpoint",
        "save",
        "finished",
    ]


def _enable_deployed_preview(
    mode: str, monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    if mode == "encrypted":
        monkeypatch.setenv("MONORI_BANK_PREVIEW_KEY", Fernet.generate_key().decode())
        monkeypatch.setenv("MONORI_LOCAL_PREVIEW_UNMASKED", "1")
        for item in client.get("/api/connections/available").json():
            if item["bank"] == "fns":
                assert "browserPreview" not in item
            else:
                assert item["browserPreview"] is True


def _park_preview(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    factory = MagicMock()
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    page = MagicMock()
    context.pages = [page]
    page.frames = [page]
    page.screenshot.return_value = b"synthetic-png"
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)

    def park(connector: YandexPayConnector, _page: playwright.Page) -> None:
        connector.ask_sms(ConnectorChallenge(kind="code", prompt="Fixture"))

    monkeypatch.setattr(YandexPayConnector, "ensure_logged_in", park)
    return page


def _preview_runner(mode: str, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    service = TestClient(sync_service.app, base_url="http://127.0.0.1:8010")

    def forward(request: httpx.Request) -> httpx.Response:
        result = service.request(
            request.method, request.url.path, content=request.content, headers=dict(request.headers)
        )
        if mode == "encrypted" and request.url.path.endswith("/preview"):
            assert b"synthetic-png" not in result.content
            assert request.headers["X-Monori-Preview"] != preview_key()
        return httpx.Response(
            result.status_code, content=result.content, headers=dict(result.headers)
        )

    url = "http://worker" if mode == "encrypted" else "http://127.0.0.1:8010"
    worker = httpx.Client(base_url=url, transport=httpx.MockTransport(forward))
    runner = RemoteRunner(url, client=worker) if mode != "local" else LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    return service


@pytest.mark.parametrize("mode", ["local", "encrypted"])
@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("cid", ["yandex_pay", "split"], indirect=True)
def test_preview_before_first_question(
    mode: str, cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, *, legacy: bool
) -> None:
    _enable_deployed_preview("encrypted", monkeypatch, client)
    page = _park_preview(monkeypatch)
    started, release = Event(), Event()
    key = str(uuid4())
    path = f"/api/connections/{cid}/sync"
    image = path + "/preview-image"
    header = {connections.RUN_HEADER: f"request:{key}"}
    assert client.post(path, headers={"X-Sync-Preview-Key": "invalid"}).status_code == 422

    def login(connector: YandexPayConnector, browser: playwright.Page) -> None:
        started.set()
        while not release.wait(0.01):
            connector.pause(browser, 1)
        connector.ask_sms(ConnectorChallenge(kind="code", prompt="Fixture"))

    monkeypatch.setattr(YandexPayConnector, "ensure_logged_in", login)
    _preview_runner(mode, monkeypatch)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            client.post,
            path,
            json=None if legacy else WEEK,
            headers={"X-Sync-Preview-Key" if legacy else "Idempotency-Key": key},
        )
        try:
            assert started.wait(3)
            assert (
                client.post(
                    image, headers={connections.RUN_HEADER: f"request:{uuid4()}"}
                ).status_code
                == 409
            )
            page.screenshot.assert_not_called()
            assert client.post(image, headers=header).content == b"synthetic-png"
            assert not pending.done()
        finally:
            release.set()
        assert pending.result().json()["status"] == "awaiting_sms"
    assert client.post(image, headers=header).status_code == 200
    assert client.post(f"/api/connections/{cid}/cancel").status_code == 200
    assert client.post(image, headers=header).status_code == 409


@pytest.mark.parametrize("mode", ["local", "remote", "encrypted"])
def test_preview_is_owner_only_and_does_not_consume_the_question(
    mode: str, cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = f"/api/connections/{cid}/sync"
    image = path + "/preview-image"
    monkeypatch.delenv("MONORI_LOCAL_PREVIEW_KEY", raising=False)
    assert client.post(image).status_code == 404
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_KEY", uuid4().hex)
    _enable_deployed_preview(mode, monkeypatch, client)
    service = _preview_runner(mode, monkeypatch)
    page = _park_preview(monkeypatch)
    assert client.post(image).status_code == 409
    assert service.post(
        f"/runs/{cid}/preview", headers={"X-Monori-Preview": preview_key()}
    ).status_code == (404 if mode == "encrypted" else 409)
    question = client.post(path, json=WEEK)
    assert question.json()["status"] == "awaiting_sms"
    other = login_as(client, "another@example.com")
    assert client.post(image, headers=other).status_code == 404
    assert service.post(f"/runs/{cid}/preview").status_code == 404
    header = {connections.RUN_HEADER: question.headers[connections.RUN_HEADER]}
    assert client.post(image, headers={connections.RUN_HEADER: str(uuid4())}).status_code == 409
    page.screenshot.assert_not_called()
    with monkeypatch.context() as scoped:
        scoped.setattr(
            connections, "_load", MagicMock(side_effect=AssertionError("full session read"))
        )
        response = client.post(image, headers=header)
    assert response.status_code == 200
    assert response.content == b"synthetic-png"
    assert response.headers["content-type"] == "image/png"
    assert "no-store" in response.headers["cache-control"]
    assert "path" not in page.screenshot.call_args.kwargs
    assert "mask" not in page.screenshot.call_args.kwargs
    assert "opacity: 0" in page.screenshot.call_args.kwargs["style"]
    assert client.post(image, headers=header).status_code == 200
    assert page.screenshot.call_count == 2
    if mode == "encrypted":
        monkeypatch.setenv("MONORI_PREVIEW_S3_ENDPOINT", "fixture.invalid")
        monkeypatch.delenv("MONORI_PREVIEW_STORAGE_KEY", raising=False)
        assert client.post(image, headers=header).status_code == 503
        with monkeypatch.context() as scoped:
            scoped.setattr(connections.preview_storage, "store_preview", lambda *_: None)
            scoped.setattr(
                connections,
                "_preview_owner",
                MagicMock(
                    side_effect=[
                        UUID(header[connections.RUN_HEADER]),
                        UUID(header[connections.RUN_HEADER]),
                        uuid4(),
                    ]
                ),
            )
            assert client.post(image, headers=header).status_code == 409
    page.screenshot.side_effect = RuntimeError("closed")
    assert client.post(image, headers=header).status_code == 409
    assert client.post(f"/api/connections/{cid}/cancel").status_code == 200
    assert client.post(image, headers=header).status_code == 409


@pytest.mark.usefixtures("pay_runner")
@pytest.mark.parametrize("start", ["2000-01-01", "2026-01-01"])
def test_current_year_needs_no_challenge(
    start: str, cid: int, client: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Calendar(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            return cls(2026, 12, 16, 12, tzinfo=tz)

    monkeypatch.setattr(yandex_pay, "datetime", Calendar)
    monkeypatch.setenv("MONORI_YANDEX_CONFIRM_YEAR", "1")
    factory = MagicMock()
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    page = MagicMock()
    context.pages = [page]
    page.url = YandexPayConnector.HISTORY_URL
    page.locator.return_value.count.return_value = 0
    page.evaluate.return_value = True
    page.content.return_value = (
        "<main>"
        + "".join(
            f'<h3>{heading}</h3><a aria-haspopup="true" href="#{index}"><p>X</p><p>-100 ₽</p></a>'
            for index, heading in enumerate(
                ["Сегодня", "Вчера", "14 декабря", "2 января", "31 декабря 2025", "30 декабря 2025"]
            )
        )
        + "</main>"
    )
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    path = f"/api/connections/{cid}"
    payload = {"period": {"kind": "custom", "start": start, "end": "2026-12-16"}}
    monkeypatch.setattr(manual_sync, "datetime", Calendar)
    for _ in range(2):
        answer = client.post(path + "/sync", json=payload)
        assert answer.status_code == 200
        assert answer.json()["periods"][0]["outcome"] == "partial"
    assert answer.json()["inserted"] == 0
    assert answer.json()["skipped"] == (5 if start == "2000-01-01" else 4)
    assert len(api.snapshot().transactions) == (5 if start == "2000-01-01" else 4)


def test_legacy_preview_requires_active_local_browser(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MONORI_LOCAL_PREVIEW_KEY", "fixture")
    runner = LocalRunner()
    monkeypatch.setattr(connections, "get_runner", lambda: runner)
    token = uuid4()
    monkeypatch.setattr(connections, "_legacy_runs", MagicMock(get=MagicMock(return_value=token)))
    response = client.post(
        f"/api/connections/{cid}/sync/preview-image", headers={connections.RUN_HEADER: str(token)}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Browser preview unavailable"


@pytest.mark.usefixtures("pay_runner")
def test_remembered_pay_pin_is_consumed_once_then_forgotten_on_failure(
    cid: int, client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    factory = MagicMock()
    context = (
        factory.return_value.__enter__.return_value.chromium.launch_persistent_context.return_value
    )
    monkeypatch.setattr(playwright, "load_sync_playwright", lambda: factory)
    context.cookies.return_value = [{"name": "fixture", "value": "session"}]
    page = MagicMock(url=YandexPayConnector.HISTORY_URL)
    context.pages = [page]
    page.locator.return_value.count.return_value = 0
    field = MagicMock()
    field.count.return_value = 1
    node = field.element_handle.return_value
    node.get_attribute.return_value = "none"
    card = MagicMock()
    card.all_inner_texts.return_value = ["Pay card"]
    history = False

    def locate(selector: str) -> MagicMock:
        if selector.startswith("input[inputmode='none']:visible:") and not history:
            return field
        if selector.startswith("input:visible") and not history:
            return field
        return card if selector == "main:visible button:visible" else page.locator.return_value

    def typed(value: str, **_kwargs: int) -> None:
        nonlocal history
        assert value == "0347"
        history = node.type.call_count != 2

    page.locator.side_effect = locate
    node.type.side_effect = typed
    page.evaluate.side_effect = lambda script, _arg=None: (
        "enter" if "field.closest" in script and not history else True
    )
    fixtures = Path(__file__).parents[1] / "fixtures"
    page.content.side_effect = [
        (fixtures / f"yandex_pay_week_{part}.html").read_text() for part in ("start", "end")
    ] * 3
    path = f"/api/connections/{cid}"
    history = True
    assert client.post(path + "/sync", json=WEEK).status_code == 200
    for index in range(3):
        history = False
        result = client.post(path + "/sync", json=WEEK)
        if index == 1:
            assert result.status_code == 502
        else:
            assert result.json()["challenge"]["kind"] == "pin"
            result = client.post(
                path + "/sms",
                json={"challengeId": result.json()["challengeId"], "code": "remember:0347"},
            )
            assert result.status_code == 200
        assert '"0347"' not in result.text
        assert "remember:0347" not in result.text
        assert 'pay_pin"' not in result.text
    assert node.type.call_count == 3
    assert "remember:0347" not in caplog.text
