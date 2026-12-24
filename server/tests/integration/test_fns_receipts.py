# Copyright (c) 2026
"""Receipt imports must never change ledger rows or cross accounts."""

import pytest
from fastapi.testclient import TestClient

from monori.server.tests.conftest import Api, login_as

pytestmark = pytest.mark.integration
URL = "/api/fns-receipts"
HEADER = "receipt_id,dateTime,operationType,totalSum,ecashTotalSum,user,userInn,retailPlace,buyer\n"
ROWS = (
    "a,2026-03-01T10:00:00,1,100,72.50,Shop,123,Market,secret\n"
    "b,2026-03-02T10:00:00,2,72.5,72.5,Shop,123,Market,secret\n"
    "c,2026-03-03T10:00:00,1,72.5,0,Shop,123,Market,secret\n"
)


def test_preview_and_decisions(api: Api, client: TestClient) -> None:
    """Use cashless rubles and refund direction; preserve manual overrides."""
    tx = api.tx("2026-03-01T11:00:00", -7250)
    refund = api.tx("2026-03-02T10:00:00", 7250)
    before = api.tx_by(tx)
    files = {"file": ("receipts.csv", HEADER + ROWS + ROWS)}
    url = f"{URL}/{tx}"
    preview = client.post(URL, files=files)
    assert preview.status_code == 200, preview.text
    assert preview.json()["matched"] == 2
    assert client.get(url).json() == []
    assert client.post(URL + "?commit=true", files=files).json()["new"] == 3
    assert any(e["linked"] == refund for e in client.get(f"{URL}/{refund}").json())
    assert "secret" not in client.get(url).text
    assert client.put(url, json={"previous": "a", "key": "c", "link": True}).is_success
    assert client.put(url, json={"previous": "a", "key": "c", "link": False}).status_code == 409
    assert client.put(url, json={"previous": "c", "key": "c", "link": False}).is_success
    assert client.post(URL + "?commit=true", files=files).json()["new"] == 0
    assert all(x["manual"] and x["linked"] is None for x in client.get(url).json())
    assert api.tx_by(tx) == before
    client.headers.update(login_as(client, "another@example.com"))
    assert client.get(url).status_code == 404


def test_ambiguous_and_delayed(api: Api, client: TestClient) -> None:
    """Neither competing receipts nor competing transactions may auto-link."""
    api.tx("2026-03-01T10:00:00", -7250)
    api.tx("2026-03-01T12:00:00", -7250)
    api.tx("2026-03-05T12:00:00", 7250)
    api.tx("2026-03-06T12:00:00", -7250)
    rows = HEADER + ROWS + "d,2026-03-06,1,72.5,72.5,,,,\ne,2026-03-06,1,72.5,72.5,,,,\n"
    report = client.post(URL, files={"file": ("r.csv", rows)}).json()
    assert report == {
        "new": 5,
        "matched": 0,
        "skipped": 1,
        "ambiguous": 4,
        "unmatched": 0,
        "windows": [3, 3, 3, 4],
        "conflicts": [3, 3, 3, 3],
    }
    bad = client.post(URL + "?commit=true", files={"file": ("r.csv", rows + "invalid\n")})
    assert bad.status_code == 422
