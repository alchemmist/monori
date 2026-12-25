# Copyright (c) 2026
"""Normalize only the fields needed for matching."""

import pytest

from monori.common import JsonObject, JsonValue
from monori.server.app.fns import Receipt, receipt_from_fiscal

DATA: JsonObject = {
    "fiscalDriveNumber": "001",
    "fiscalDocumentNumber": 2,
    "fiscalSign": "03",
    "operationType": 1,
    "dateTime": "2026-03-01T10:00:00",
    "totalSum": 100.0,
    "ecashTotalSum": 72.51,
    "buyer": "not retained",
    "items": [{"name": "not retained"}],
}


def test_fns_normalization() -> None:
    """Use the cashless component, even on a mixed payment."""
    assert receipt_from_fiscal(DATA) == Receipt(
        "001:2:03", "2026-03-01T10:00:00", 10000, -7251, 1, "", "", ""
    )
    assert receipt_from_fiscal({**DATA, "operationType": 2}).amount == 7251
    assert receipt_from_fiscal({**DATA, "ecashTotalSum": 0}).amount == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("fiscalDriveNumber", "1:2"),
        ("fiscalSign", None),
        ("fiscalSign", 3.0),
        ("totalSum", -1),
        ("ecashTotalSum", 100.01),
        ("ecashTotalSum", 0.001),
        ("operationType", 5),
        ("dateTime", "2026-02-29"),
        ("user", {}),
    ],
)
def test_invalid_fiscal_data(name: str, value: JsonValue) -> None:
    """Reject invalid records instead of rounding amounts or corrupting identities."""
    with pytest.raises((KeyError, ValueError, TypeError)):
        receipt_from_fiscal({**DATA, name: value})
