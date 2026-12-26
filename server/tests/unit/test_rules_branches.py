# Copyright (c) 2026
"""Behavioral pins for the main branches of the ordered rules engine."""

from typing import Any

import pytest
from pydantic import ValidationError

from monori.server.app.domain_types import TransactionSource
from monori.server.app.rules import Condition, Engine, Facts, Group, Rule, Rules


def merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    values = dict(base)
    values.update(overrides)
    return values


def facts(**overrides: object) -> Facts:
    values = merge(
        {
            "description": "Coffee Shop",
            "amount": -1500,
            "date": "2026-03-15T10:00:00",
            "bank_category": "Cafe",
            "mcc": "5812",
            "account": 7,
            "source": TransactionSource.IMPORT,
        },
        dict(overrides),
    )
    return Facts(**values)


def condition(**overrides: object) -> Condition:
    values = merge({"field": "description", "op": "contains", "value": "coffee"}, dict(overrides))
    return Condition(**values)


def group(mode: str, nodes: list[Any]) -> Group:
    return Group(mode=mode, nodes=nodes)


@pytest.mark.parametrize(
    ("op", "expected"),
    [
        ("contains", True),
        ("excludes", False),
        ("equals", False),
        ("starts", True),
    ],
)
def test_text_conditions_pick_the_right_branch(op: str, expected: object) -> None:
    assert condition(op=op).matches(facts()) is expected


def test_text_operations_compare_lowercase_and_preserve_missing_case_results() -> None:
    assert condition(field="description", op="starts", value="COFFEE").matches(facts()) is True
    assert condition(field="description", op="starts", value="SHOP").matches(facts()) is False
    assert condition(field="description", op="contains", value="shop").matches(facts()) is True
    assert condition(field="mcc", op="equals", value="5812").matches(facts()) is True
    assert condition(field="comment", op="contains", value="x").matches(facts()) is False


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"op": "above", "value": "1400"}, True),
        ({"op": "above", "value": "1500"}, False),
        ({"op": "below", "value": "1600"}, True),
        ({"op": "below", "value": "1500"}, False),
        ({"op": "at least", "value": "1500"}, True),
        ({"op": "at most", "value": "1500"}, True),
        ({"op": "at most", "value": "1499"}, False),
        ({"op": "equals", "value": "1500"}, True),
        ({"op": "between", "value": "1000", "end": "2000"}, True),
        ({"op": "between", "value": "1500", "end": "1500"}, True),
        ({"op": "between", "value": "2000", "end": "1000"}, ValidationError),
    ],
)
def test_amount_conditions_use_the_absolute_magnitude(overrides: dict, expected: object) -> None:
    overrides["field"] = "amount"
    if expected is ValidationError:
        with pytest.raises(ValidationError):
            condition(**overrides)
        return
    assert condition(**overrides).matches(facts(amount=1500)) is expected
    assert condition(**overrides).matches(facts(amount=-1500)) is expected


def test_account_and_direction_conditions_branch_on_their_fields() -> None:
    assert condition(field="account", op="equals", value="7").matches(facts()) is True
    assert condition(field="account", op="equals", value="8").matches(facts()) is False
    assert (
        condition(field="direction", op="equals", value="expense").matches(facts(amount=-1500))
        is True
    )
    assert (
        condition(field="direction", op="equals", value="income").matches(facts(amount=1500))
        is True
    )
    assert (
        condition(field="direction", op="equals", value="expense").matches(facts(amount=0)) is True
    )
    assert (
        condition(field="direction", op="equals", value="income").matches(facts(amount=0)) is False
    )
    assert (
        condition(field="direction", op="equals", value="expense").matches(facts(amount=1500))
        is False
    )


def test_direction_and_account_conditions_reject_incompatible_operators() -> None:
    with pytest.raises(ValidationError):
        condition(field="direction", op="contains", value="income")
    with pytest.raises(ValidationError):
        condition(field="direction", op="equals", value="unknown")
    with pytest.raises(ValidationError):
        condition(field="account", op="above", value="1")


@pytest.mark.parametrize(
    ("op", "value", "end", "expected"),
    [
        ("year", "2026", "", True),
        ("year", "2025", "", False),
        ("month", "03", "", True),
        ("month", "04", "", False),
        ("month", "12", "", False),
        ("before", "2026-03-16", "", True),
        ("after", "2026-03-14", "", True),
        ("equals", "2026-03-15", "", True),
        ("between", "2026-03-01", "2026-03-31", True),
        ("between", "2026-03-15", "2026-03-15", True),
        ("between", "2026-04-01", "2026-04-30", False),
    ],
)
def test_date_conditions_match_the_day_prefix(
    op: str, value: str, end: str, expected: object
) -> None:
    condition_ = condition(field="date", op=op, value=value, end=end)
    assert condition_.matches(facts()) is expected


@pytest.mark.parametrize(
    "overrides",
    [
        {"op": "year", "value": "26"},
        {"op": "month", "value": "13"},
        {"op": "month", "value": "3"},
        {"op": "before", "value": "2026-3-15"},
        {"op": "after", "value": "05/15/2026"},
        {"op": "between", "value": "2026-03-31", "end": "2026-03-01"},
        {"op": "between", "value": "2026-03-01", "end": "garbage"},
        {"op": "contains", "value": "coffee"},
    ],
)
def test_date_conditions_reject_invalid_values(overrides: dict) -> None:
    overrides["field"] = "date"
    with pytest.raises(ValidationError):
        condition(**overrides)


def test_text_fields_reject_range_and_ordinal_operators() -> None:
    with pytest.raises(ValidationError):
        condition(field="description", op="above", value="coffee")
    with pytest.raises(ValidationError):
        condition(field="description", op="year", value="2026")


def test_group_modes_short_circuit_their_children() -> None:
    never = condition(op="equals", value="nope")
    always = condition(op="contains", value="coffee")
    assert (
        group("all", [always, condition(field="mcc", op="equals", value="5812")]).matches(facts())
        is True
    )
    assert group("all", [never, always]).matches(facts()) is False
    assert group("any", [never, always]).matches(facts()) is True
    assert (
        group("any", [never, condition(field="mcc", op="equals", value="9999")]).matches(facts())
        is False
    )


def rules(*items: Rule) -> Rules:
    return Rules(version=1, revision=1, rules=list(items))


def rule(id_: str, when: Group, *, category: int = 3, enabled: bool = True) -> Rule:
    return Rule(id=id_, name=id_, enabled=enabled, when=when, category=category)


def engine(document: Rules, signs: dict, keywords: list) -> Engine:
    return Engine(document=document, signs=signs, keywords=keywords, accounts={7})


def coffee_rule(id_: str = "r1", *, enabled: bool = True, category: int = 3) -> Rule:
    return rule(id_, group("all", [condition()]), category=category, enabled=enabled)


def test_engine_returns_enabled_sign_compatible_hits_in_priority_order() -> None:
    document = rules(coffee_rule("first", category=3), coffee_rule("second", category=4))
    doc = engine(document, {3: -1, 4: -1}, [])
    assert [r.id for r in doc.hits(facts())] == ["first", "second"]
    assert doc.action(facts())[0] == 3
    assert engine(document, {3: 1}, []).hits(facts()) == []
    assert engine(rules(coffee_rule("off", enabled=False)), {3: -1}, []).hits(facts()) == []


def test_engine_falls_back_to_keywords_only_when_no_custom_rule_hits() -> None:
    document = rules(coffee_rule("strict", category=3))
    doc = engine(document, {3: -1, 5: -1, 9: -1}, [(5, ["market"]), (9, ["shop"])])
    assert doc.action(facts(description="Coffee Shop"))[0] == 3
    assert doc.action(facts(description="Farmers Market"))[0] == 5
    assert doc.action(facts(description="Farmers Market", amount=1500))[0] is None


def test_engine_keeps_keyword_priority_and_ignores_rows_without_any_word() -> None:
    doc = engine(
        Rules(version=1, revision=0, rules=[]), {2: -1, 1: -1}, [(2, ["coffee"]), (1, ["shop"])]
    )
    assert doc.action(facts())[0] == 2
    assert doc.action(facts(description="No Match At All"))[0] is None
    assert doc.action(facts(amount=1500))[0] is None
    assert (
        engine(
            Rules(version=1, revision=0, rules=[]), {2: 1}, [(2, ["coffee"]), (1, ["shop"])]
        ).action(facts())[0]
        is None
    )


def deep(depth: int) -> Group:
    node: Group = group("all", [condition()])
    for _ in range(depth - 1):
        node = group("all", [node])
    return node


def test_rules_document_rejects_deep_nesting_duplicate_ids_and_too_many_terms() -> None:
    rules(coffee_rule("a"))
    with pytest.raises(ValidationError):
        rules(coffee_rule("a"), coffee_rule("a"))
    with pytest.raises(ValidationError):
        rules(rule("deep", deep(6)))
    assert rules(rule("deep", deep(5))).rules[0].id == "deep"


def leafs(base: int) -> list[Condition]:
    return [condition(field="mcc", op="equals", value=f"{base + i}") for i in range(30)]


def test_rules_document_bounds_the_total_term_count() -> None:
    below = [rule(f"r{b}", group("all", leafs(5810 + 100 * b))) for b in range(33)]
    assert len(rules(*below).rules) == 33
    with pytest.raises(ValidationError):
        rules(*below, rule("extra", group("all", leafs(9000))))


def test_rules_document_requires_the_known_version_and_a_non_negative_revision() -> None:
    assert len(rules(coffee_rule("a")).rules) == 1
    with pytest.raises(ValidationError):
        Rules(version=2, revision=1, rules=[])
    with pytest.raises(ValidationError):
        Rules(version=1, revision=-1, rules=[])


def test_group_rejects_empty_node_lists() -> None:
    with pytest.raises(ValidationError):
        group("all", [])
    with pytest.raises(ValidationError):
        group("either", [condition()])
