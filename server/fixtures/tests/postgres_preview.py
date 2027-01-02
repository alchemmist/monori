# Copyright (c) 2026
"""Use a separate non-superuser database matching Kosm's ownership model."""

import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.postgres import Copy, RefusedError
from monori.server.fixtures.preview import _initialize, _migrate
from monori.server.fixtures.tests.postgres import sign_in

_PRINCIPAL = "kosm_test"


def _run(url: str, password: str) -> Copy:
    with closing(Connection(url)) as db, db:
        return _initialize(db, _PRINCIPAL, password)


@pytest.fixture
def preview(pg_target: str, monkeypatch: pytest.MonkeyPatch) -> str:
    url = make_conninfo(
        host=os.environ["MONORI_TEST_CLUSTER"], port=55442, user=_PRINCIPAL, dbname=_PRINCIPAL
    )
    with psycopg.connect(pg_target, autocommit=True) as db:
        db.execute("DROP DATABASE IF EXISTS kosm_test")
        db.execute("DROP ROLE IF EXISTS kosm_test")
        db.execute("CREATE ROLE kosm_test LOGIN NOINHERIT")
        db.execute("CREATE DATABASE kosm_test OWNER kosm_test")
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    monkeypatch.setenv("MONORI_REVIEWER_EMAIL", "reviewer@example.invalid")
    return url


def test_migration_restart_and_ownership(preview: str, password: str) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(_run, preview, password) for _ in range(2)]
        first, second = [job.result(timeout=30) for job in jobs]
    assert first.created != second.created
    assert first.ids == second.ids
    client = sign_in("reviewer", password)
    ledger = client.get("/api/snapshot").json()
    assert len(ledger["transactions"]) == 960
    assert len(ledger["budgets"]) == 259
    assert len(ledger["transfers"]) == 72
    assert not ledger["connections"]
    denied = client.post(
        "/api/connections", json={"bank": "fns", "kind": "direct", "credentials": {}}
    )
    assert denied.status_code == 403
    item = first.ids["purchase.pending"]
    client.patch(f"/api/transactions/{item}", json={"comment": "reviewer note"}).raise_for_status()
    assert not _run(preview, password).created
    with pytest.raises(RefusedError, match="identity"):
        _run(preview, secrets.token_urlsafe(32))
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT is_admin FROM users").fetchall() == [(0,)]
        assert db.execute("SELECT comment FROM transactions WHERE id=%s", (item,)).fetchone() == (
            "reviewer note",
        )
        assert db.execute("SELECT count(*) FROM transactions").fetchone() == (961,)
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "INSERT INTO bank_connections(user_id,bank,kind,created_at,updated_at) "
                "VALUES (%s,'fns','direct','2026-01-01','2026-01-01')",
                (first.user_id,),
            )
        db.rollback()


def test_previous_disabled_user_not_reused(preview: str, password: str) -> None:
    with closing(Connection(preview)) as db, db:
        _migrate(db)
        db.execute("CREATE TABLE preview_seed_v1(id integer PRIMARY KEY)")
        db.execute(
            "INSERT INTO users(email,email_canonical,password_hash,created_at) VALUES "
            "('preview@example.invalid','preview@example.invalid','disabled','2025-01-01')"
        )
        db.execute(
            "INSERT INTO accounts(user_id,name,type) SELECT id,'Synthetic cash','cash' FROM users"
        )
    copy = _run(preview, password)
    with psycopg.connect(preview) as db:
        legacy = db.execute(
            "SELECT u.password_hash,a.name FROM users u JOIN accounts a ON u.id=a.user_id "
            "WHERE u.id<>%s",
            (copy.user_id,),
        ).fetchall()
        assert legacy == [("disabled", "Synthetic cash")]
        assert db.execute("SELECT count(*) FROM fixture_copies").fetchone() == (1,)


def test_refusal_precedes_schema(preview: str, password: str, pg_target: str) -> None:
    with pytest.raises(RefusedError, match="unprivileged"):
        _run(pg_target, password)
    with psycopg.connect(preview) as db:
        db.execute("CREATE TABLE unrelated(id integer)")
    with pytest.raises(RefusedError, match="nonempty"):
        _run(preview, password)
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT to_regclass('public.users')").fetchone() == (None,)


def test_legacy_recurring_preview(preview: str, password: str) -> None:
    copy = _run(preview, password)
    payment = copy.ids["purchase.pending"]
    with psycopg.connect(preview) as db:
        db.execute("""
            DROP TABLE onboarding_progress, financial_create_receipts, push_outbox, push_devices;
            ALTER TABLE transactions DROP COLUMN base_amount, DROP COLUMN actual_account_amount;
            ALTER TABLE users DROP COLUMN base_currency, DROP COLUMN time_zone;
            DROP TABLE exchange_rates;
            ALTER TABLE recurring_occurrences DROP COLUMN reminder_snapshot;
            CREATE FUNCTION check_recurring_sign() RETURNS trigger LANGUAGE plpgsql
                AS $$ BEGIN RETURN NEW; END $$;
            CREATE TRIGGER recurring_category_sign BEFORE UPDATE OF group_id ON categories
                FOR EACH ROW EXECUTE FUNCTION check_recurring_sign();
            CREATE TRIGGER recurring_group_sign BEFORE UPDATE OF type_id ON category_groups
                FOR EACH ROW EXECUTE FUNCTION check_recurring_sign();
            UPDATE alembic_version SET version_num='0047';
            INSERT INTO recurring_transactions
                (user_id,account_id,amount,frequency,start_date,next_date,auto_create,created_at)
                SELECT user_id,id,-300,'daily','2026-01-01','2026-01-03',0,'2026-01-01'
                FROM accounts LIMIT 1;
            INSERT INTO recurring_occurrences VALUES (1,'2026-01-02',NULL,1);
        """)
        db.execute("INSERT INTO recurring_occurrences VALUES (1,'2026-01-01',%s,0)", (payment,))
    with closing(Connection(preview)) as broken, broken.raw.transaction(force_rollback=True):
        broken.execute(
            "ALTER TABLE recurring_occurrences DROP CONSTRAINT recurring_occurrences_pkey"
        )
        with pytest.raises(RefusedError, match="0047"):
            _migrate(broken)
        assert broken.execute("SELECT version_num FROM alembic_version").fetchall() == [("0047",)]
        assert broken.execute("SELECT to_regclass('exchange_rates')").fetchone() == (None,)
    assert _run(preview, password).ids == copy.ids
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0052",)]
        assert db.execute(
            "SELECT count(*) FROM transactions"
            " WHERE base_amount IS NOT NULL OR actual_account_amount IS NOT NULL"
        ).fetchone() == (0,)
        assert db.execute("SELECT base_currency,time_zone FROM users").fetchall() == [
            ("RUB", "UTC")
        ]
        assert db.execute("SELECT * FROM exchange_rates").fetchall() == []
        assert db.execute("SELECT to_regprocedure('check_recurring_sign()')").fetchone() == (None,)
        assert db.execute("""
            SELECT id,amount,next_date,due_date,transaction_id,reminder_pending,
                   reminder_snapshot::json->>'nextDate',reminder_snapshot::json->>'amount'
            FROM recurring_transactions JOIN recurring_occurrences ON recurring_id=id
            ORDER BY due_date
        """).fetchall() == [
            (1, -300, "2026-01-03", "2026-01-01", payment, 0, None, None),
            (1, -300, "2026-01-03", "2026-01-02", None, 1, "2026-01-02", "-300"),
        ]
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute("INSERT INTO recurring_occurrences VALUES (1,'2026-01-01')")
        with pytest.raises(psycopg.errors.UniqueViolation):
            db.execute("INSERT INTO recurring_occurrences VALUES (1,'2026-01-03',%s)", (payment,))


def _debit_preview(preview: str, password: str) -> Copy:
    copy = _run(preview, password)
    with psycopg.connect(preview) as db:
        db.execute("""
            DROP TABLE onboarding_progress, financial_create_receipts, push_outbox, push_devices;
            UPDATE alembic_version SET version_num='0049';
            ALTER TABLE transactions RENAME COLUMN actual_account_amount TO actual_account_debit;
            ALTER TABLE transactions ADD CHECK (actual_account_debit >= 0);
        """)
        db.execute(
            "UPDATE transactions SET comment='reviewer note',base_amount=-101 WHERE id=%s",
            (copy.ids["purchase.pending"],),
        )
    return copy


def test_0049_debit_preview_restarts_without_reseeding(preview: str, password: str) -> None:
    copy = _debit_preview(preview, password)
    item = copy.ids["purchase.pending"]
    with pytest.raises(RefusedError, match="identity"):
        _run(preview, secrets.token_urlsafe(32))
    with psycopg.connect(preview) as db:
        assert db.execute(
            "SELECT comment,base_amount,actual_account_debit FROM transactions WHERE id=%s",
            (item,),
        ).fetchone() == ("reviewer note", -101, None)
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("UPDATE transactions SET actual_account_debit=-1 WHERE id=%s", (item,))
    assert _run(preview, password).ids == copy.ids
    with psycopg.connect(preview) as db:
        assert db.execute(
            "SELECT comment,base_amount,actual_account_amount FROM transactions WHERE id=%s",
            (item,),
        ).fetchone() == ("reviewer note", -101, None)
        db.execute("UPDATE transactions SET actual_account_amount=-100 WHERE id=%s", (item,))
    assert not _run(preview, password).created
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0052",)]
        assert db.execute(
            "SELECT comment,base_amount,actual_account_amount FROM transactions WHERE id=%s",
            (item,),
        ).fetchone() == ("reviewer note", -101, -100)


def test_0049_debit_preview_refuses_drift(preview: str, password: str) -> None:
    copy = _debit_preview(preview, password)
    query = "SELECT id,comment,base_amount,actual_account_debit FROM transactions ORDER BY id"
    for change in (
        "UPDATE transactions SET actual_account_debit=0",
        "ALTER TABLE transactions ADD COLUMN actual_account_amount BIGINT",
        "ALTER TABLE transactions ALTER COLUMN actual_account_debit SET DEFAULT 0",
        "ALTER TABLE transactions ALTER COLUMN base_amount TYPE INTEGER",
        "ALTER TABLE transactions ADD CHECK (actual_account_debit < 100)",
        "ALTER TABLE transactions ADD UNIQUE (base_amount)",
        "ALTER TABLE transactions DROP CONSTRAINT transactions_actual_account_debit_check",
        (
            "ALTER TABLE transactions DROP CONSTRAINT transactions_actual_account_debit_check,"
            " ADD CONSTRAINT transactions_actual_account_debit_check"
            " CHECK (actual_account_debit >= -1)"
        ),
    ):
        with closing(Connection(preview)) as db, db.raw.transaction(force_rollback=True):
            db.execute(change)
            before = db.execute(query).fetchall()
            with pytest.raises(RefusedError, match="0049"):
                _migrate(db)
            assert db.execute(query).fetchall() == before
            assert db.execute("SELECT user_id FROM fixture_copies").fetchall() == [(copy.user_id,)]


def test_conflicting_onboarding_preview_preserves_reviewer(preview: str, password: str) -> None:
    copy = _run(preview, password)
    with psycopg.connect(preview) as db:
        db.execute("DROP TABLE financial_create_receipts, push_outbox, push_devices")
        db.execute("UPDATE alembic_version SET version_num='0050'")
        db.execute("INSERT INTO onboarding_progress VALUES (%s, 2, 4, 0, 1)", (copy.user_id,))
    with pytest.raises(psycopg.errors.DuplicateTable):
        _run(preview, password)
    with psycopg.connect(preview) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0050",)]
        assert db.execute("SELECT to_regclass('financial_create_receipts')").fetchone() == (None,)
        assert db.execute("SELECT * FROM onboarding_progress").fetchall() == [
            (copy.user_id, 2, 4, 0, 1)
        ]
