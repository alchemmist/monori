# Copyright (c) 2026
import pytest
from fastapi.testclient import TestClient

from monori.server.app.currencies import catalog

pytestmark = pytest.mark.integration


def test_currency_catalog_serves_the_ordered_account_choices(anon: TestClient) -> None:
    response = anon.get("/api/currencies")
    assert response.status_code == 200
    entries = response.json()
    assert entries == catalog()
    assert [entry["code"] for entry in entries if entry["accountPicker"] is True] == [
        "RUB",
        "USD",
        "EUR",
        "GBP",
        "KZT",
        "BYN",
        "GEL",
        "AMD",
        "TRY",
        "AED",
        "CNY",
        "RSD",
    ]
    assert entries[4] == {
        "code": "CHF",
        "name": "Swiss franc",
        "symbol": "CHF",
        "minorUnits": 2,
        "accountPicker": False,
    }
