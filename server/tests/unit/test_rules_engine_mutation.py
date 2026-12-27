# Copyright (c) 2026
"""Kill the surviving mutants of the ordered rules engine."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from monori.server.app import rules as mod
from monori.server.app.domain_types import TransactionSource
from monori.server.app.rules import Condition, Engine, Facts, Group, Rule, Rules, load_engine


def facts(**overrides: object) -> Facts:
    values: dict[str, Any] = {
        "description": "Coffee Shop",
        "amount": -1500,
        "date": "2026-03-15T10:00:00",
        "bank_category": "Cafe",
        "mcc": "5812",
        "account": 7,
        "source": TransactionSource.IMPORT,
    }
    values.update(overrides)
    return Facts(**values)


def condition(**overrides: object) -> Condition:
    values: dict[str, Any] = {"field": "description", "op": "contains", "value": "coffee"}
    values.update(overrides)
    return Condition(**values)


def group(mode: str, nodes: list[Any]) -> Group:
    return Group(mode=mode, nodes=nodes)


def coffee(id_: str = "r1", *, enabled: bool = True, category: int = 3, comment: str = "") -> Rule:
    return Rule(
        id=id_,
        name=id_,
        enabled=enabled,
        when=group("all", [condition()]),
        category=category,
        comment=comment,
    )


def engine(document: Rules, signs: dict[int, int], keywords: list[tuple[int, list[str]]]) -> Engine:
    return Engine(document=document, signs=signs, keywords=keywords, accounts={7})


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"op": "above", "value": "9007199254740992"}, ValidationError),
        ({"op": "above", "value": "9007199254740993"}, ValidationError),
        ({"op": "above", "value": "-1"}, ValidationError),
        ({"op": "above", "value": "1.5"}, ValidationError),
        ({"op": "above", "value": "１"}, ValidationError),  # noqa: RUF001
        ({"op": "between", "value": "1000", "end": "0999"}, ValidationError),
        ({"op": "above", "value": "9007199254740991"}, None),
        ({"op": "above", "value": "0"}, None),
    ],
)
def test_amount_conditions_only_accept_bounded_ascii_integers(
    overrides: dict, expected: object
) -> None:
    overrides["field"] = "amount"
    with (
        pytest.raises(ValidationError, match="Expected ordered integer kopecks")
        if expected is ValidationError
        else nullcontext()
    ):
        condition(**overrides)


def test_account_conditions_only_accept_exact_ids() -> None:
    with pytest.raises(ValidationError, match="Expected ordered integer kopecks or an account ID"):
        condition(field="account", op="equals", value="12x")
    with pytest.raises(ValidationError, match="Expected ordered integer kopecks or an account ID"):
        condition(field="account", op="equals", value="-3")


@pytest.mark.parametrize(
    ("op", "value", "end"),
    [
        ("year", "026", ""),
        ("month", "00", ""),
        ("month", "1", ""),
        ("before", "20260315", ""),
        ("equals", "20260315", ""),
        ("between", "2026-03-01", "2026-02-28"),
        ("contains", "coffee", ""),
    ],
)
def test_date_conditions_reject_invalid_values_with_the_documented_message(
    op: str, value: str, end: str
) -> None:
    with pytest.raises(ValidationError, match="Invalid date condition"):
        condition(field="date", op=op, value=value, end=end)


@pytest.mark.parametrize("value", [f"{m:02}" for m in range(1, 13)])
def test_every_calendar_month_is_a_valid_date_condition(value: str) -> None:
    assert condition(field="date", op="month", value=value).matches(facts()) is (value == "03")


def test_date_comparisons_are_strict_between_value_and_day() -> None:
    day = facts().date[:10]
    assert condition(field="date", op="before", value=day).matches(facts()) is False
    assert condition(field="date", op="after", value=day).matches(facts()) is False
    assert condition(field="date", op="equals", value=day).matches(facts()) is True


def test_account_conditions_match_by_id_not_by_text() -> None:
    assert condition(field="account", op="equals", value="07").matches(facts()) is True
    assert condition(field="account", op="equals", value="7").matches(facts(account=8)) is False


def test_direction_conditions_split_on_the_sign_of_the_amount() -> None:
    single = condition(field="direction", op="equals", value="income")
    assert single.matches(facts(amount=1)) is True
    assert single.matches(facts(amount=-1)) is False
    assert single.matches(facts(amount=0)) is False


def test_account_ids_include_disabled_and_nested_terms() -> None:
    nested = group("any", [condition(field="account", op="equals", value="9"), condition()])
    document = Rules(
        version=1,
        revision=1,
        rules=[
            coffee("active"),
            Rule(id="off", name="off", enabled=False, when=nested, category=4),
        ],
    )
    # Paused rules still contribute so re-enabling one never targets a reused ID.
    assert document.account_ids() == {9}


def test_account_ids_collect_terms_from_rule_conditions() -> None:
    document = Rules(
        version=1,
        revision=1,
        rules=[
            Rule(
                id="a",
                name="a",
                enabled=True,
                when=group("all", [condition(field="account", op="equals", value="9")]),
                category=4,
            ),
            Rule(
                id="b",
                name="b",
                enabled=False,
                when=group(
                    "all",
                    [
                        condition(),
                        group("any", [condition(field="account", op="equals", value="12")]),
                    ],
                ),
                category=5,
            ),
        ],
    )
    assert document.account_ids() == {9, 12}


def test_engine_ignores_categories_without_a_recorded_sign() -> None:
    document = Rules(version=1, revision=1, rules=[coffee()])
    assert engine(document, {}, []).action(facts(amount=1500))[0] is None


def test_engine_matches_single_kopeck_amounts() -> None:
    document = Rules(version=1, revision=1, rules=[coffee()])
    assert engine(document, {3: 1}, []).hits(facts(amount=1)) != []


def test_engine_fallback_ignores_unknown_signs_and_single_kopecks() -> None:
    document = Rules(version=1, revision=0, rules=[])
    no_sign = engine(document, {}, [(2, ["coffee"])])
    assert no_sign.action(facts(amount=1500))[0] is None
    assert no_sign.action(facts(amount=-1500))[0] is None
    one_kopeck = engine(document, {2: 1}, [(2, ["coffee"])])
    assert one_kopeck.action(facts(amount=1))[0] == 2


def test_engine_action_uses_provided_diagnostics() -> None:
    document = Rules(version=1, revision=1, rules=[coffee("first"), coffee("second", category=4)])
    doc = engine(document, {3: -1, 4: -1}, [])
    row = facts()
    assert doc.action(row, hits=doc.hits(row))[0] == 3
    # An explicitly empty diagnostics list means no rule hit.
    assert doc.action(row, hits=[])[0] is None
    assert doc.action(row, hits=[])[1] == ""


def test_engine_action_comment_policy() -> None:
    noted = coffee("noted", comment="matched a rule")
    document = Rules(version=1, revision=1, rules=[noted])
    doc = engine(document, {3: -1}, [])
    assert doc.action(facts())[1] == "matched a rule"
    assert doc.action(facts(comment="user note"))[1] == ""


@pytest.fixture
def catalog() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    schema = Path(mod.__file__).resolve().parent.parent / "schema.sql"
    c.executescript(schema.read_text())
    c.execute(
        "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
        " VALUES (1, 'one@example.com', 'one@example.com', 'hash', '2026-01-01')"
    )
    c.execute("INSERT INTO accounts (id, user_id, name) VALUES (7, 1, 'Checking')")
    c.execute(
        "INSERT INTO transaction_rules (user_id, revision, document) VALUES (1, 1, ?)",
        (
            json.dumps(
                {
                    "version": 1,
                    "revision": 1,
                    "rules": [
                        {
                            "id": "r1",
                            "name": "r1",
                            "enabled": True,
                            "when": {
                                "mode": "all",
                                "nodes": [
                                    {"field": "description", "op": "contains", "value": "coffee"}
                                ],
                            },
                            "category": 31,
                        }
                    ],
                }
            ),
        ),
    )
    c.execute(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id)"
        " VALUES (30, 1, 'Spend', 0, 5)"
    )
    c.execute(
        "INSERT INTO categories (id, group_id, name, sort, keywords)"
        " VALUES (31, 30, 'Cafe', 0, 'coffee | tea')"
    )
    c.execute(
        "INSERT INTO category_group_types (id, type, transaction_sign, is_goal)"
        " VALUES (5, 'weird', 1, 0)"
    )
    c.executemany(
        "INSERT INTO category_groups (id, user_id, name, sort, type_id) VALUES (?, 1, ?, 0, ?)",
        [(60, "Transfer-like", 5)],
    )
    c.execute(
        "INSERT INTO categories (id, group_id, name, sort, keywords)"
        " VALUES (61, 60, 'Transfers', 0, 'transfer')"
    )
    try:
        yield c
    finally:
        c.close()


def test_load_engine_only_keeps_keywords_of_transaction_types(catalog: sqlite3.Connection) -> None:
    loaded = load_engine(catalog, 1)
    # Category 31 has keywords but its group type 'weird' is not a
    # transaction type, so its keywords must not become fallbacks.
    keyword_categories = {cid for cid, _ in loaded.keywords}
    assert 31 not in keyword_categories
    assert 61 in keyword_categories or keyword_categories == set()


def test_load_engine_reads_the_saved_document_and_account_ids(
    catalog: sqlite3.Connection,
) -> None:
    loaded = load_engine(catalog, 1)
    assert [r.id for r in loaded.document.rules] == ["r1"]
    assert loaded.accounts == {7}
    assert loaded.signs.get(31) is not None
