# Copyright (c) 2026
"""Calendar, reproducibility and rejection contracts for authored inputs."""

import json
from datetime import date

import pytest
from pydantic import JsonValue, ValidationError

from monori.server.fixtures.__main__ import main
from monori.server.fixtures.story import STORY, generate


def test_manifest(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.argv", ["fixtures"])
    main()
    assert json.loads(capsys.readouterr().out) == {
        "as_of": "2026-06-15",
        "version": 1,
        "seed": 822,
        "entries": 959,
        "fingerprint": "5643b105692b843057fb80cbf4f14da474102801c2c0c4601a69dd6024426b9d",
    }
    monkeypatch.setattr("sys.argv", ["fixtures", "--as-of", "2026-01-01", "--seed", "0", "--story"])
    main()
    payload = json.loads(capsys.readouterr().out)
    assert STORY.validate_json(json.dumps(payload["story"])) == generate(date(2026, 1, 1), 0)


def test_calendar() -> None:
    story = generate()
    assert story == generate()
    assert story.fingerprint() != generate(seed=823).fingerprint()
    assert any(e.day == date(2024, 2, 29) for e in story.entries)
    june = [e for e in story.entries if e.day >= date(2026, 6, 1)]
    assert sum(e.amount for e in june if e.category == "coffee") == -8 * 23500
    assert sum(e.amount for e in june if e.category == "salary") == 14500000
    assert sum(e.amount for e in june if e.category == "rent") == -6500000
    assert sum(e.amount for e in june if e.incoming_from) == 3600000
    assert sum(e.amount for e in story.entries if e.account == "account.old") == -120000
    for day in (date(2026, 12, 31), date(2027, 1, 1), date(2028, 2, 29)):
        rows = generate(day).entries
        assert rows[-1].day == day
        assert len({(e.day.year, e.day.month) for e in rows}) == 36
        assert sum(e.category == "salary" for e in rows) == 36


@pytest.mark.parametrize(
    ("key", "changes", "reason"),
    [
        ("purchase.coat", {"account": "other"}, "unknown account"),
        ("purchase.coat", {"category": "other"}, "unknown category"),
        ("purchase.coat", {"amount": 1.2}, "int_type"),
        ("salary.2026-06", {"category": "rent"}, "category kind"),
        (
            "purchase.picnic",
            {"parts": [["salary", -60001], ["food", -40000]]},
            "split category",
        ),
        ("refund.atlas", {"account": "account.reserve"}, "cross-budget refund"),
        ("refund.atlas", {"category": "salary"}, "category kind"),
        ("cash.in.2026-06", {"incoming_from": ""}, "missing original"),
        ("purchase.coat", {"key": "account.main"}, "duplicate key"),
        ("purchase.coat", {"day": "2027-01-01"}, "future"),
        ("purchase.picnic", {"amount": -1}, "split total"),
        ("refund.coat.second", {"amount": 800000}, "excess refund"),
        ("refund.coat.partial", {"refund_of": "missing"}, "missing original"),
        ("cash.in.2026-06", {"hidden": True}, "hidden or split link"),
        ("cash.in.2026-06", {"amount": 1}, "unbalanced transfer"),
    ],
)
def test_invalid_history(key: str, changes: dict[str, JsonValue], reason: str) -> None:
    data = STORY.dump_python(generate(), mode="json")
    next(e for e in data["entries"] if e["key"] == key).update(changes)
    with pytest.raises(ValidationError) as caught:
        STORY.validate_json(json.dumps(data))
    error = caught.value.errors()[0]
    assert reason == error["type"] or reason in error["msg"]
