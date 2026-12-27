# Copyright (c) 2026
"""Signed-in scenario contracts for version 2 of the household."""

import psycopg

from monori.server.fixtures.postgres import seed
from monori.server.fixtures.story import generate
from monori.server.fixtures.tests.postgres import sign_in


def test_rules_preview_apply_and_reuse(password: str) -> None:
    story = generate()
    copy = seed(story, password)
    client = sign_in("demo", password)
    rules = client.get("/api/rules").json()
    assert rules["revision"] == 1
    assert [r["enabled"] for r in rules["rules"]] == [True, True, False]
    history = client.get("/api/rules/activity").json()
    assert len(history) == 1
    assert history[0]["at"] == "2026-06-15T12:00:00+00:00"
    assert history[0]["count"] == 3
    summary = client.get("/api/rules/summary").json()
    assert summary["conflicts"] == 1
    assert summary["pending"] == 1
    preview = client.post("/api/rules/preview?pending=true", json=rules).json()
    assert len(preview["rows"]) == 1
    row = preview["rows"][0]
    assert row["id"] == copy.ids["purchase.pending"]
    assert row["hits"] == ["rule.flowers", "rule.corner"]
    assert row["category"] == copy.ids["gifts"]
    assert row["tx"]["category_id"] is None
    response = client.post("/api/rules/apply", json={"token": preview["token"]})
    assert response.json() == {"updated": 1}
    assert not seed(story, password).created
    ledger = client.get("/api/snapshot").json()
    purchase = next(r for r in ledger["transactions"] if r["id"] == row["id"])
    assert purchase["categoryId"] == copy.ids["gifts"]
    assert purchase["comment"] == "For Mum 🌷"
    assert client.get("/api/rules/summary").json()["pending"] == 0


def test_private_dashboard_and_rules(password: str) -> None:
    story = generate()
    a = seed(story, password)
    b = seed(story, password, name="reviewer")
    client = sign_in("reviewer", password)
    assert client.get(f"/api/dashboard/layout?owner_id={a.user_id}").status_code == 403
    url = f"/api/dashboard/layout?owner_id={b.user_id}"
    layout = client.get(url).json()
    assert layout["revision"] == 1
    items = {item["i"]: item for item in layout["items"]}
    assert len(items) == 40
    assert {k for k in items if k.startswith("account:")} == {
        f"account:{b.ids[acc.key]}" for acc in story.accounts
    }
    assert items["metric:saved"]["x"] == 0
    assert items["year:report"]["y"] == 4
    assert items["year:discipline"]["h"] == 10
    assert items["chart:trend"]["w"] == 48
    rules = client.get("/api/rules").json()
    assert [r["category"] for r in rules["rules"]] == [
        b.ids["gifts"],
        b.ids["food"],
        b.ids["books"],
    ]
    layout["items"] = []
    assert client.put(url, json=layout).json() == {"revision": 2, "items": []}
    assert not seed(story, password, name="reviewer").created
    assert client.get(url).json() == {"revision": 2, "items": []}


def test_goal_lifecycle_and_currency(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    client = sign_in("demo", password)
    data = client.get("/api/snapshot").json()
    goals = {c["id"]: c for c in data["categories"] if c["goalTarget"] is not None}
    assert len(goals) == 3
    for key, status, target, funded, deadline in [
        ("goal.home", "active", 252000000, 126000000, "2029-06-01"),
        ("goal.bike", "achieved", 320000, 320000, "2026-06-01"),
        ("goal.campus", "archived", 450000, 450000, "2023-10-01"),
    ]:
        goal = goals[copy.ids[key]]
        assert goal["goalTarget"] == target
        assert goal["goalStatus"] == status
        assert goal["archived"] == (status == "archived")
        assert goal["goalTargetDate"] == deadline
        assert sum(b["amount"] for b in data["budgets"] if b["categoryId"] == goal["id"]) == funded
    assert (
        sum(
            t["amount"]
            for t in data["transactions"]
            if t["accountId"] == copy.ids["account.reserve"]
        )
        == 126000000
    )
    with psycopg.connect(pg_target) as db:
        assert db.execute(
            "SELECT base_currency FROM users WHERE id=%s", (copy.user_id,)
        ).fetchone() == ("RUB",)
        assert db.execute("SELECT count(*) FROM exchange_rates").fetchone() == (0,)
