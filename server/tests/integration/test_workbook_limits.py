# Copyright (c) 2026
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import BoundedSemaphore, Event
from unittest.mock import Mock
from zipfile import ZIP_DEFLATED, ZipFile

import httpx2
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from starlette.datastructures import UploadFile

from monori.server.app.routers import imports
from monori.server.app.workbook import limits, upload
from monori.server.app.workbook.sheet_values import WorkbookError

pytestmark = pytest.mark.integration


def _book() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Transactions"
    sheet.append(["Operation date", "Operation amount"])
    book.create_sheet("Notes").append(["note"])
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _post(client: TestClient, action: str, data: bytes) -> httpx2.Response:
    return client.post(
        f"/api/import/workbook/{action}",
        files={"file": ("book.xlsx", data, "application/octet-stream")},
        data={"mapping": "{}"},
    )


def test_workbook_request_boundary(client: TestClient) -> None:
    path = "/api/import/workbook/preview"
    files = {"file": ("book.xlsx", bytes(upload.MAX_FILE_BYTES), "application/octet-stream")}
    probe = client.build_request("POST", path, files=files, data={"mapping": "{}"})
    padding = upload.MAX_REQUEST_BYTES - int(probe.headers["content-length"])
    for extra, expected in ((0, 400), (1, 413)):
        mapping = "{}" + " " * (padding + extra)
        response = client.post(path, files=files, data={"mapping": mapping})
        assert int(response.request.headers["content-length"]) == upload.MAX_REQUEST_BYTES + extra
        assert response.status_code == expected


@pytest.mark.parametrize("action", ["preview", "commit"])
def test_workbook_file_boundary(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    data = _book()
    maximum = len(data) + 1
    monkeypatch.setattr(upload, "MAX_FILE_BYTES", maximum)
    for payload in (data, data + b"\0"):
        response = _post(client, action, payload)
        assert response.status_code == 200, response.text

    parse = Mock(side_effect=AssertionError)
    monkeypatch.setattr(imports, "parse_workbook", parse)
    monkeypatch.setattr(imports, "_connection", Mock(side_effect=AssertionError))
    slots = Mock()
    slots.acquire.return_value = False
    monkeypatch.setattr(upload, "_SLOTS", slots)
    response = _post(client, action, data + b"\0\0")
    slots.acquire.assert_not_called()
    assert response.status_code == 413
    assert response.json()["detail"] == f"workbook exceeds {maximum} uploaded bytes"
    parse.assert_not_called()


def test_workbook_archive_limits_before_parsing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _book()
    compressed = BytesIO(data)
    with ZipFile(compressed, "a", compression=ZIP_DEFLATED) as archive:
        archive.writestr("xl/media/padding.bin", bytes(256 * 1024))
    assert len(compressed.getvalue()) < 10 * 1024
    monkeypatch.setattr(imports, "parse_workbook", Mock(side_effect=AssertionError))
    monkeypatch.setattr(imports, "_connection", Mock(side_effect=AssertionError))
    for limit, maximum, resource, payload in (
        ("MAX_ENTRIES", 1, "archive entries", data),
        ("MAX_UNCOMPRESSED_BYTES", 256 * 1024, "uncompressed bytes", compressed.getvalue()),
        ("MAX_SHEETS", 1, "sheets", data),
        ("MAX_ROWS", 1, "rows", data),
        ("MAX_CELLS", 2, "cells", data),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(limits, limit, maximum)
            for action in ("preview", "commit"):
                response = _post(client, action, payload)
                assert response.status_code == 400
                assert response.json()["detail"] == f"workbook exceeds {maximum} {resource}"


def test_workbook_concurrent_rejections(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = Event(), Event()
    data = _book()
    closed: list[bool] = []
    close = UploadFile.close

    async def record_close(file: UploadFile) -> None:
        await close(file)
        closed.append(file.file.closed)

    def reject(_: bytes) -> None:
        started.set()
        assert release.wait(timeout=30)
        msg = "invalid workbook"
        raise WorkbookError(msg)

    monkeypatch.setattr(UploadFile, "close", record_close)
    monkeypatch.setattr(upload, "_SLOTS", BoundedSemaphore(1))
    monkeypatch.setattr(imports, "parse_workbook", reject)
    monkeypatch.setattr(imports, "_connection", Mock(side_effect=AssertionError))
    with ThreadPoolExecutor(max_workers=4) as pool:
        first = pool.submit(_post, client, "preview", data)
        try:
            assert started.wait(timeout=30)
            busy = [
                pool.submit(_post, client, action, data)
                for action in ("commit", "preview", "commit")
            ]
            for request in busy:
                response = request.result(timeout=30)
                assert response.status_code == 503
                assert response.json()["detail"] == "workbook import busy; retry later"
        finally:
            release.set()
        assert first.result().status_code == 400
    assert _post(client, "commit", data).status_code == 400
    assert closed == [True] * 5


def test_workbook_unrelated_xml_metadata(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    buffer = BytesIO(_book())
    with ZipFile(buffer, "a") as archive:
        archive.writestr(
            "customXml/item1.xml", '<report xmlns="urn:report"><sheet>Summary</sheet></report>'
        )
        archive.writestr(
            "customXml/item2.xml",
            '<row xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" r="1000000"/>',
        )
        count = len(archive.infolist())
    data = buffer.getvalue()
    monkeypatch.setattr(limits, "MAX_ROWS", 2)
    for action in ("preview", "commit"):
        response = _post(client, action, data)
        assert response.status_code == 200, response.text
    monkeypatch.setattr(limits, "MAX_ROWS", 1)
    assert _post(client, "preview", data).json()["detail"] == "workbook exceeds 1 rows"
    monkeypatch.setattr(limits, "MAX_ENTRIES", count - 1)
    response = _post(client, "commit", data)
    assert response.json()["detail"] == f"workbook exceeds {count - 1} archive entries"
