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


@pytest.mark.parametrize(
    "rows",
    [
        "",
        "a,2026-03-01,3,100,100,,,,\n",
        "a,2026-03-01,1,100,100.01,,,,\n",
        "a,2026-03-01,1,100,0.001,,,,\n",
        "a,2026-02-29,1,100,100,,,,\n",
        ",2026-03-01,1,100,100,,,,\n",
        ROWS + "a,2026-03-01,1,101,50,,,,\n",
    ],
)
def test_reject_invalid_batch(client: TestClient, rows: str) -> None:
    """Invalid data must not replace a receipt or silently round the amount."""
    result = client.post(URL + "?commit=true", files={"file": ("r.csv", HEADER + rows)})
    assert result.status_code == 422
    assert result.json() == {"detail": "Expected a valid receipts.csv from lkdr_parser."}


def test_reject_oversized_export(client: TestClient) -> None:
    """Reject oversized uploads before parsing any rows."""
    files = {"file": ("r.csv", b"x" * (8 * 1024 * 1024 + 1))}
    result = client.post(URL, files=files)
    assert result.status_code == 413
    assert result.json() == {"detail": "Choose a CSV smaller than 8 MB."}


def test_match_after_transaction_arrives(api: Api, client: TestClient) -> None:
    """Re-evaluate open receipts but leave occupied transactions alone."""
    files = {"file": ("r.csv", HEADER + ROWS)}
    upload = URL + "?commit=true"
    assert client.post(upload, files=files).json()["unmatched"] == 2
    tx = api.tx("2026-03-01T10:00:00", -7250)
    assert client.post(upload, files=files).json()["matched"] == 1
    entries = client.get(f"{URL}/{tx}").json()
    assert next(e for e in entries if e["linked"] == tx) == {
        "linked": tx,
        "manual": False,
        "receipt": {
            "key": "a",
            "issued": "2026-03-01T10:00:00",
            "seller": "Shop",
            "place": "Market",
            "inn": "123",
            "total": 10000,
            "amount": -7250,
            "operation": 1,
        },
    }
    more = {"file": ("r.csv", HEADER + ROWS.replace("a,2026", "other,2026"))}
    assert client.post(upload, files=more).json()["matched"] == 0
    assert client.put(
        f"{URL}/{tx}", json={"previous": "a", "key": "other", "link": False}
    ).is_success
    assert client.post(upload, files=more).json()["skipped"] == 2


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
