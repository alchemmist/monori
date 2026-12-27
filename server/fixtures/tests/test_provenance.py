# Copyright (c) 2026
"""Statement identity and receipt input contracts."""

import json
from datetime import date

import pytest
from pydantic import ValidationError

from monori.server.fixtures.provenance import STATEMENT, parse_sample
from monori.server.fixtures.story import STORY, generate


def test_shared_statement_rolls_into_previous_year() -> None:
    assert generate(date(2026, 2, 1)).evidence.text == STATEMENT
    story = generate(date(2026, 1, 1))
    first, second = parse_sample(story.evidence.text)
    assert (first.date, first.amount, first.description) == ("2025-12-05T10:00:00", -10000, "Lenta")
    assert (second.date, second.amount, second.description) == (
        "2025-12-06T11:00:00",
        -20000,
        "Okey",
    )
    assert all(r.mcc == "5411" and r.currency == "RUB" for r in (first, second))
    assert {r.key for r in story.evidence.receipts} == {"0:1:0", "0:2:0", "0:3:0", "0:4:0"}
    assert all(not r.inn and r.seller.startswith("Synthetic ") for r in story.evidence.receipts)


@pytest.mark.parametrize("text", ["", STATEMENT + "incomplete", STATEMENT * 2])
def test_reject_invalid_sample(text: str) -> None:
    with pytest.raises(ValueError, match="two-row"):
        parse_sample(text)


@pytest.mark.parametrize("field", ["amount", "seller", "key"])
def test_receipt_mutation(field: str) -> None:
    data = STORY.dump_python(generate(), mode="json")
    receipts = data["evidence"]["receipts"]
    receipts[0][field] = receipts[1][field]
    with pytest.raises(ValidationError, match="receipt drift"):
        STORY.validate_json(json.dumps(data))


def test_statement_mutation() -> None:
    data = STORY.dump_python(generate(), mode="json")
    data["evidence"]["text"] = STATEMENT
    with pytest.raises(ValidationError, match="statement or receipt drift"):
        STORY.validate_json(json.dumps(data))


@pytest.mark.parametrize("field", ["amount", "account", "missing"])
def test_ledger_disagrees_with_statement(field: str) -> None:
    data = STORY.dump_python(generate(), mode="json")
    row = next(e for e in data["entries"] if e["key"] == "statement.lenta")
    if field == "missing":
        data["entries"].remove(row)
    else:
        row[field] = -10001 if field == "amount" else "account.cash"
    with pytest.raises(ValidationError, match=r"statement\.lenta: missing or inconsistent import"):
        STORY.validate_json(json.dumps(data))
