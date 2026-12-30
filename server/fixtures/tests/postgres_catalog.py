# Copyright (c) 2026
"""Mutation probes run only on a fresh PostgreSQL test database."""

import json
from contextlib import closing
from dataclasses import replace

import pytest

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.catalog import inspect_coverage
from monori.server.fixtures.policy import EXCEPTIONS, TABLES
from monori.server.fixtures.postgres import seed
from monori.server.fixtures.story import generate


def test_catalog_drift(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    with closing(Connection(pg_target)) as db:
        assert not inspect_coverage(db, copy.user_id).errors
        db.execute("CREATE TABLE recurring_payments (active boolean)")
        db.execute("CREATE TABLE unclassified_empty ()")
        db.execute("ALTER TABLE budgets ADD COLUMN recurring boolean")
        db.execute("ALTER TABLE transactions ALTER COLUMN description DROP NOT NULL")
        db.execute("ALTER TABLE accounts DROP CONSTRAINT accounts_type_check")
        db.execute("ALTER TABLE accounts DROP CONSTRAINT accounts_user_id_fkey")
        db.execute("ALTER TABLE transfers ADD CONSTRAINT new_check CHECK (id IS NOT NULL)")
        db.execute("CREATE TYPE billing_state AS ENUM ('scheduled','paused')")
        db.execute("ALTER TABLE feature_usage DROP COLUMN count")
        db.execute("ALTER TABLE transfer_rejections RENAME TO former_rejections")
        errors = "\n".join(inspect_coverage(db, copy.user_id).errors)
    for key in (
        "recurring_payments",
        "unclassified_empty",
        "recurring?",
        "description?",
        "accounts_type_check",
        "accounts_user_id_fkey",
        "new_check",
        "billing_state.paused",
        "feature_usage",
        "transfer_rejections: stale table policy",
    ):
        assert key in errors


def test_household_leaves_transaction_amounts_null(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    with closing(Connection(pg_target)) as db:
        assert db.execute(
            "SELECT count(*),count(t.base_amount),count(t.actual_account_amount)"
            " FROM transactions t JOIN accounts a ON a.id=t.account_id WHERE a.user_id=?",
            (copy.user_id,),
        ).fetchone() == (961, 0, 0)
        db.execute(
            "UPDATE transactions SET base_amount=-100,actual_account_amount=-100 WHERE id=?",
            (copy.ids["purchase.pending"],),
        )
        errors = "\n".join(inspect_coverage(db, copy.user_id).errors)
    assert "transactions.base_amount: stale or unjustified" in errors
    assert "transactions.actual_account_amount: stale or unjustified" in errors


def test_household_has_no_recurring_schedule(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    with closing(Connection(pg_target)) as db:
        zone = db.execute("SELECT time_zone FROM users WHERE id=?", (copy.user_id,)).fetchone()
        assert zone == ("UTC",)
        db.execute(
            "INSERT INTO recurring_transactions "
            "(user_id,account_id,amount,frequency,start_date,next_date,created_at) "
            "VALUES (?,?,-100,'monthly','2026-06-01','2026-07-01','2026-06-01')",
            (copy.user_id, copy.ids["account.main"]),
        )
        db.execute(
            "INSERT INTO recurring_occurrences (recurring_id,due_date) "
            "SELECT id,start_date FROM recurring_transactions WHERE user_id=?",
            (copy.user_id,),
        )
        errors = "\n".join(inspect_coverage(db, copy.user_id).errors)
    assert "recurring_transactions: expected empty" in errors
    assert "recurring_occurrences: expected empty" in errors


def test_no_cross_tenant_credit(pg_target: str, password: str) -> None:
    target = seed(generate(), password)
    seed(generate(), password, name="other")
    with closing(Connection(pg_target)) as db:
        assert not inspect_coverage(db, target.user_id).errors
        db.execute("DELETE FROM budgets WHERE category_id=?", (target.ids["rent"],))
        db.execute("UPDATE accounts SET off_budget=0 WHERE user_id=?", (target.user_id,))
        db.execute(
            "UPDATE categories SET goal_status='active' WHERE id=?", (target.ids["goal.bike"],)
        )
        db.execute(
            "UPDATE transactions SET comment='' WHERE account_id=?", (target.ids["account.main"],)
        )
        db.execute("DELETE FROM dashboard_layouts WHERE user_id=?", (target.user_id,))
        db.execute("DELETE FROM fns_receipts WHERE user_id=?", (target.user_id,))
        db.execute("UPDATE users SET is_admin=1 WHERE id=?", (target.user_id,))
        db.execute("INSERT INTO mcp_tokens(user_id,digest) VALUES (?,'test')", (target.user_id,))
        errors = "\n".join(inspect_coverage(db, target.user_id).errors)
    for key in (
        "budgets: expected 259",
        "accounts.off_budget",
        "categories.goal_status",
        "transactions.comment",
        "dashboard_layouts: expected 1",
        "fns_receipts: expected 4",
        "users.is_admin",
        "mcp_tokens: expected empty",
    ):
        assert key in errors
    assert password not in errors


def test_unjustified_exceptions(
    pg_target: str, password: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = seed(generate(), password)
    monkeypatch.setitem(EXCEPTIONS, "users.last_login", "TODO")
    monkeypatch.setitem(EXCEPTIONS, "accounts.removed", "No longer in the schema.")
    monkeypatch.setitem(
        TABLES, "sync_schedules", replace(TABLES["sync_schedules"], expected="skip")
    )
    with closing(Connection(pg_target)) as db:
        errors = "\n".join(inspect_coverage(db, copy.user_id).errors)
    assert "users.last_login: stale or unjustified" in errors
    assert "accounts.removed: stale field" in errors
    assert "sync_schedules: justified exception" in errors


def test_amount_drift_with_unchanged_coverage(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    with closing(Connection(pg_target)) as db:
        db.execute("UPDATE splits SET amount=amount+1 WHERE amount=-60001")
        db.execute(
            "UPDATE transactions SET amount=amount+1 WHERE id=?", (copy.ids["refund.atlas"],)
        )
        db.execute(
            "UPDATE transactions SET amount=amount+1 WHERE id=(SELECT min(in_tx_id) FROM transfers)"
        )
        errors = inspect_coverage(db, copy.user_id).errors
    assert {error.split(":")[0] for error in errors} == {
        "transfers",
        "refund_links",
        "splits",
        "transactions",
    }


def test_lookup_must_resolve_owned_facts(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    other = seed(generate(), password, name="other")
    key = "purchase.pending"
    with closing(Connection(pg_target)) as db:
        report = inspect_coverage(db, copy.user_id)
        assert not report.errors
        assert report.resolved == {"accounts": 5, "categories": 10, "goals": 3, "transactions": 961}
        for lookup, expected in (
            ('{"key":1,"key":2}', "duplicate keys"),
            (json.dumps({"untrusted": 1}), "missing or unexpected"),
            (json.dumps(copy.ids | {key: other.ids[key]}), key),
            (json.dumps(copy.ids | {key: copy.ids["purchase.coat"]}), key),
        ):
            db.execute("UPDATE fixture_copies SET lookup=? WHERE user_id=?", (lookup, copy.user_id))
            errors = inspect_coverage(db, copy.user_id).errors
            assert len(errors) == 1
            assert expected in errors[0]
            assert "untrusted" not in errors[0]


def test_lookup_checks_category_and_source_per_purchase(pg_target: str, password: str) -> None:
    copy = seed(generate(), password)
    with closing(Connection(pg_target)) as db:
        db.execute(
            "UPDATE transactions SET category_id=? WHERE id=?",
            (copy.ids["coffee"], copy.ids["groceries.2026-06-15"]),
        )
        db.execute(
            "UPDATE transactions SET source='manual' WHERE id=?", (copy.ids["statement.lenta"],)
        )
        result = inspect_coverage(db, copy.user_id)
        assert result.resolved["transactions"] == 959
        errors = "\n".join(result.errors)
        assert "groceries.2026-06-15" in errors
        assert "statement.lenta" in errors
