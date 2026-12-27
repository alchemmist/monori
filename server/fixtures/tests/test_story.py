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
        "version": 3,
        "seed": 822,
        "entries": 961,
        "fingerprint": "fa758366e999d0daaa01b4eaa2ad3e4d2984da724e8d3ef0a1389802baea915a",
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


@pytest.mark.parametrize(
    ("section", "index", "changes", "reason"),
    [
        ("goals", 0, {"target": 126000000}, "active goal funded"),
        ("goals", 0, {"start": "2023-07-12"}, "goal month"),
        ("goals", 0, {"end": "2026-07-01"}, "goal window"),
        ("goals", 1, {"deadline": "2025-01-01"}, "goal deadline"),
        ("goals", 1, {"target": 320001}, "goal shortfall"),
        ("rules", 0, {"category": "goal.home"}, "invalid rule category"),
        ("rules", 1, {"category": "salary"}, "invalid rule category"),
        ("rules", 2, {"category": "missing"}, "invalid rule category"),
        ("rules", 0, {"key": "goal.home"}, "duplicate key"),
        ("cards", 0, {"key": "account.unknown"}, "unexpected cards"),
        ("cards", 1, {"x": 0}, "unexpected cards"),
    ],
)
def test_invalid_scenarios(
    section: str, index: int, changes: dict[str, JsonValue], reason: str
) -> None:
    data = STORY.dump_python(generate(), mode="json")
    data[section][index].update(changes)
    with pytest.raises(ValidationError, match=reason):
        STORY.validate_json(json.dumps(data))


def test_goal_calendar_and_dashboard() -> None:
    story = generate(date(2028, 2, 29))
    home, bike, campus = story.goals
    assert len(home.periods()) == 36
    assert home.start == date(2025, 3, 1)
    assert home.deadline == date(2031, 2, 1)
    assert bike.periods() == (
        date(2027, 10, 1),
        date(2027, 11, 1),
        date(2027, 12, 1),
        date(2028, 1, 1),
    )
    assert len(campus.periods()) == 3
    occupied: set[tuple[bool, int, int]] = set()
    assert len({card.key for card in story.cards}) == 40
    for card in story.cards:
        assert card.x + card.width <= 48
        for x in range(card.x, card.x + card.width):
            for y in range(card.y, card.y + card.height):
                point = (card.key.startswith("year:"), x, y)
                assert point not in occupied
                occupied.add(point)
