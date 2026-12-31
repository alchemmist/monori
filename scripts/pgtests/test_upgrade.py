"""Run only with the disposable cluster fixture in scripts/pgtests/run.sh."""

import sqlite3
from contextlib import closing
from fractions import Fraction
from pathlib import Path

import psycopg
import pytest
from alembic import command

from monori.server.app.auth import user_by_id
from monori.server.app.db import _alembic_config
from monori.server.app.deps import conn, snapshot
from monori.server.app.routers.transaction_refunds import link_refund
from monori.server.app.routers.transactions_models import RefundBody
from monori.server.app.workbook.export import build_workbook
from monori.server.tests.exchange_rates import INVALID_QUOTES
from monori.server.tests.refund_history import add_part_link, seed_refund_history

QUOTES = [
    ("2026-01-02", "USD", 8_012_345_678_901_234_567, 100_000_000_000_000_000, "cbr"),
    ("2026-01-03", "EUR", 185, 2, "manual"),
]


@pytest.fixture(params=["0036", "0037", "0038", "0039", "0040", "0041", "0042", "0043", "0044", "0045", "0046", "0047", "0048", "0049", "0050"])
def pg_source(tmp_path, request):
    path = tmp_path / "history.sqlite"
    target = seed_refund_history(path)
    if request.param >= "0037":
        command.upgrade(_alembic_config(path), "0037")
        add_part_link(path, target)
    if request.param >= "0038":
        command.upgrade(_alembic_config(path), "0038")
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE transactions SET currency='RUB',card='1234' WHERE id=3")
            db.commit()
    if request.param >= "0039":
        command.upgrade(_alembic_config(path), request.param)
    if request.param >= "0047":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE users SET base_currency='EUR' WHERE id=1")
            per_unit = Fraction("8012.345678901234567") / 100
            db.execute(
                "INSERT INTO exchange_rates (day,code,numerator,denominator) VALUES ('2026-01-02','USD',?,?)",
                (per_unit.numerator, per_unit.denominator),
            )
            db.execute("INSERT INTO exchange_rates VALUES (?,?,?,?,?)", QUOTES[1])
            assert db.execute("SELECT * FROM exchange_rates ORDER BY day").fetchall() == QUOTES
            if request.param >= "0048":
                db.execute("UPDATE users SET time_zone='Europe/Paris' WHERE id=1")
                db.execute("UPDATE transactions SET hash='edited',currency='USD' WHERE id=1")
            if request.param == "0050":
                db.execute("INSERT INTO onboarding_progress VALUES (1, 2, 4, 0, 1)")
            if request.param >= "0049":
                db.execute(
                    "UPDATE transactions SET base_amount=?,actual_account_amount=? WHERE id=1",
                    (-(2**63), -(2**63)),
                )
                db.execute(
                    "UPDATE transactions SET base_amount=0,actual_account_amount=? WHERE id=2",
                    (2**63 - 1,),
                )
                db.execute("UPDATE transactions SET actual_account_amount=0 WHERE id=3")
    return path


def _transaction_amounts(db, migrations, version):
    migration = (migrations / "0049_transaction_amounts.sql").read_text()
    if version == "0044":
        assert db.execute(
            "SELECT import_account_id,import_hash FROM transactions WHERE id=1"
        ).fetchone() == (10, "purchase")
    db.execute("GRANT SELECT, INSERT, UPDATE ON transactions TO monori_app")
    if version == "0048":
        for markers in ([], ["0047"], ["0047", "0048"]):
            with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0048"), db.transaction():
                db.execute("DELETE FROM alembic_version")
                for marker in markers:
                    db.execute("INSERT INTO alembic_version VALUES (%s)", (marker,))
                db.execute(migration)
        with db.transaction(force_rollback=True):
            db.execute(migration)
            assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0049",)]
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [("0048",)]
        assert not db.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name='transactions'"
            " AND column_name IN ('base_amount','actual_account_amount')"
        ).fetchall()
    if version < "0049":
        before = db.execute("SELECT * FROM transactions ORDER BY id").fetchall()
        db.execute(migration)
        assert db.execute("SELECT * FROM transactions ORDER BY id").fetchall() == [
            (*row, None, None) for row in before
        ]
    else:
        assert db.execute(
            "SELECT base_amount,actual_account_amount FROM transactions ORDER BY id"
        ).fetchall() == [(-(2**63), -(2**63)), (0, 2**63 - 1), (None, 0), (None, None)]
    if version >= "0048":
        assert db.execute(
            "SELECT amount,currency,hash,import_account_id,import_hash FROM transactions WHERE id=1"
        ).fetchone() == (-500, "USD", "edited", 10, "purchase")
        with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0048"), db.transaction():
            db.execute(migration)
        for column in ("base_amount", "actual_account_amount"):
            for privilege in ("SELECT", "INSERT", "UPDATE"):
                assert db.execute(
                    "SELECT has_column_privilege('monori_app','transactions',%s,%s)", (column, privilege)
                ).fetchone() == (True,)
        with db.transaction(force_rollback=True):
            assert db.execute(
                "INSERT INTO transactions (id,date,amount,account_id,hash)"
                " VALUES (12,'2026-01-03',-50,10,'legacy') RETURNING base_amount,actual_account_amount"
            ).fetchone() == (None, None)
            for tx_id, actual in ((1, -10000), (2, 9700), (1, 0), (1, None)):
                assert db.execute(
                    "UPDATE transactions SET actual_account_amount=%s WHERE id=%s"
                    " RETURNING actual_account_amount",
                    (actual, tx_id),
                ).fetchone() == (actual,)


def test_refund_upgrade(pg_target, pg_source):
    migrations = Path(__file__).resolve().parents[2] / "server/postgres"
    with closing(sqlite3.connect(pg_source)) as src:
        target = src.execute("SELECT uid FROM splits WHERE id=6").fetchone()[0]
        version = src.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (version,)
        if version == "0036":
            db.execute((migrations / "0037_refund_parts.sql").read_text())
        if version < "0038":
            db.execute((migrations / "0038_transaction_metadata.sql").read_text())
        if version < "0039":
            db.execute((migrations / "0039_transaction_rules.sql").read_text())
        if version < "0040":
            db.execute((migrations / "0040_announcements.sql").read_text())
        if version < "0041":
            db.execute((migrations / "0041_dashboard_layouts.sql").read_text())
        if version < "0042":
            db.execute((migrations / "0042_ledger_revision.sql").read_text())
        if version < "0043":
            db.execute((migrations / "0043_tracking_accounts.sql").read_text())
        if version < "0044":
            db.execute((migrations / "0044_fns_receipts.sql").read_text())
        if version < "0045":
            db.execute((migrations / "0045_import_identity.sql").read_text())
        db.execute("INSERT INTO accounts (id,user_id,name,type,off_budget) VALUES (11,1,'Vault','savings',1)")
        if version < "0046":
            db.execute("""
                INSERT INTO transactions (id,date,amount,account_id,category_id,transfer_id,hash)
                VALUES (5,'2026-01-03',-100,10,1,'legacy','out'),
                       (6,'2026-01-03',100,11,NULL,'legacy','in');
                INSERT INTO transfers (id,user_id,out_tx_id,in_tx_id,out_category_id,created_at)
                VALUES ('legacy',1,5,6,2,'2026-01-03');
            """)
            db.execute((migrations / "0046_uncategorized_transfers.sql").read_text())
        rates_sql = (migrations / "0047_exchange_rates.sql").read_text()
        if version == "0046":
            for marker in (None, "0045"):
                with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0046"), db.transaction():
                    db.execute("DELETE FROM alembic_version")
                    if marker:
                        db.execute("INSERT INTO alembic_version VALUES (%s)", (marker,))
                    db.execute(rates_sql)
                assert db.execute("SELECT to_regclass('public.exchange_rates')").fetchone() == (None,)
        if version < "0047":
            db.execute(rates_sql)
        if version == "0047":
            with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0046"), db.transaction():
                db.execute(rates_sql)
        if version < "0046":
            assert db.execute(
                "SELECT t.category_id,x.out_category_id FROM transactions t"
                " JOIN transfers x ON x.out_tx_id=t.id WHERE t.id=5"
            ).fetchone() == (None, 2)
        assert db.execute("SELECT base_currency FROM users WHERE id=1").fetchone() == (
            "EUR" if version >= "0047" else "RUB",
        )
        assert db.execute(
            "SELECT day,code,numerator,denominator,source FROM exchange_rates ORDER BY day"
        ).fetchall() == (QUOTES if version >= "0047" else [])
        if version == "0047":
            insert = "INSERT INTO exchange_rates (day,code,numerator,denominator) VALUES (%s,%s,%s,%s)"
            db.execute(insert, ("2024-02-29", "XYZ", 2**63 - 1, 2**63 - 1))
            invalid_quote = (psycopg.errors.CheckViolation, psycopg.errors.DatetimeFieldOverflow)
            for quote in INVALID_QUOTES:
                with pytest.raises(invalid_quote), db.transaction():
                    db.execute(insert, quote)
            for ratio in ((2**63, 1), (1, 2**63)):
                with pytest.raises(psycopg.errors.NumericValueOutOfRange), db.transaction():
                    db.execute(insert, ("2026-01-01", "USD", *ratio))
        recurring_sql = (migrations / "0048_recurring_transactions.sql").read_text()
        if version < "0048":
            db.execute(recurring_sql)
        with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0047"), db.transaction():
            db.execute(recurring_sql)
        zone = "Europe/Paris" if version >= "0048" else "UTC"
        assert db.execute("SELECT time_zone FROM users WHERE id=1").fetchone() == (zone,)
        _transaction_amounts(db, migrations, version)
        onboarding = (migrations / "0050_onboarding_progress.sql").read_text()
        if version < "0050":
            db.execute(onboarding)
            assert db.execute("SELECT * FROM onboarding_progress").fetchall() == []
        else:
            assert db.execute("SELECT * FROM onboarding_progress").fetchall() == [(1, 2, 4, 0, 1)]
        with pytest.raises(psycopg.errors.RaiseException, match="requires revision 0049"), db.transaction():
            db.execute(onboarding)
        db.execute((migrations / "grants/0050.sql").read_text())
        db.execute((migrations / "grants/0048.sql").read_text())
        db.execute((migrations / "grants/0044.sql").read_text())
        db.execute((migrations / "grants/0047.sql").read_text())
        for privilege in ("SELECT", "INSERT", "UPDATE"):
            assert db.execute(
                "SELECT has_table_privilege('monori_app', 'public.onboarding_progress', %s)", (privilege,)
            ).fetchone() == (True,)
            assert db.execute(
                "SELECT has_table_privilege('monori_app', 'public.fns_receipts', %s)", (privilege,)
            ).fetchone() == (True,)
            assert db.execute(
                "SELECT has_table_privilege('monori_app', 'public.exchange_rates', %s)", (privilege,)
            ).fetchone() == (True,)
        assert db.execute(
            "SELECT has_table_privilege('monori_app', 'public.exchange_rates', 'DELETE')"
        ).fetchone() == (False,)
        db.commit()
        if version == "0036":
            link_refund(4, RefundBody(originalId=3, partUid=target), user_by_id(1))
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0050",)
        metadata = db.execute("SELECT currency,card FROM transactions WHERE id=3").fetchone()
        assert metadata == (("RUB", "1234") if version >= "0038" else ("", ""))
        assert db.execute(
            "SELECT refund_tx_id,original_tx_id,part_uid::text,t.category_id,t.amount"
            " FROM refund_links JOIN transactions t ON t.id=refund_tx_id ORDER BY refund_tx_id"
        ).fetchall() == [(2, 1, None, 1, 200), (4, 3, target, 2, 300)]
        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            db.execute("DELETE FROM splits WHERE id=6")
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert db.execute("SELECT uid::text FROM splits WHERE id=6").fetchone() == (target,)
    with closing(conn()) as db:
        ledger = snapshot(db, 1)
    rows = {row.id: row for row in ledger.transactions}
    assert rows[2].refund_part_id is None
    assert rows[4].refund_part_id == rows[3].splits[1].uid == target
    workbook = build_workbook(ledger)
    assert workbook["DashData"].cell(row=2, column=3).value == 8
    activity = {row[0].value: row[2].value for row in workbook["2026"].iter_rows()}
    assert activity["Food"] == 7
    assert activity["Books"] == 1


def _catalog(db):
    queries = [
        "SELECT * FROM transactions ORDER BY id",
        "SELECT * FROM alembic_version",
        "SELECT * FROM onboarding_progress ORDER BY user_id",
        "SELECT * FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name, ordinal_position",
        """
        SELECT CASE WHEN relname IN ('onboarding_progress','onboarding_progress_pkey')
                    THEN to_jsonb(c) - ARRAY['oid','reltype','relfilenode','relfrozenxid','relminmxid'] ELSE to_jsonb(c) END
        FROM pg_class c WHERE relnamespace='public'::regnamespace ORDER BY relname
        """,
        """
        SELECT CASE WHEN conrelid='public.onboarding_progress'::regclass
                    THEN (to_jsonb(c) - ARRAY['oid','conrelid','conindid','conbin'])
                         || jsonb_build_object('definition',pg_get_constraintdef(oid))
                    ELSE to_jsonb(c) END
        FROM pg_constraint c WHERE connamespace='public'::regnamespace ORDER BY conname,oid
        """,
        "SELECT * FROM pg_indexes WHERE schemaname='public' ORDER BY indexname",
        "SELECT * FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename",
        """
        SELECT CASE WHEN 'public.onboarding_progress'::regclass IN (tgrelid,tgconstrrelid)
                    THEN (to_jsonb(t) - ARRAY['oid','tgname','tgrelid','tgconstrrelid','tgconstraint'])
                         || jsonb_build_object('parent',tgrelid::regclass::text,'target',tgconstrrelid::regclass::text)
                    ELSE to_jsonb(t) END
        FROM pg_trigger t WHERE tgrelid IN (SELECT oid FROM pg_class WHERE relnamespace='public'::regnamespace)
        ORDER BY oid
        """,
        "SELECT * FROM pg_policies WHERE schemaname='public' ORDER BY tablename, policyname",
    ]
    return [db.exec_driver_sql(query).all() for query in queries]


def test_refund_upgrade_alembic(pg_target):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from pglast import ast, parse_sql
    from sqlalchemy import create_engine, event
    from sqlalchemy.exc import DBAPIError

    from monori.server.postgres.graph.runner import plan, rehearse

    engine = create_engine(pg_target.replace("postgresql:", "postgresql+psycopg:"))
    migrations = Path("server/postgres")
    grant = (migrations / "grants/0050.sql").read_text()
    with closing(engine.connect()) as db:
        version = db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        if version < "0048":
            with pytest.raises(ValueError, match="Unsupported"):
                rehearse(db)
            return
        if version == "0050":
            with pytest.raises(ValueError, match="grant drift"):
                rehearse(db)
            db.rollback()
            db.exec_driver_sql(grant)
            db.commit()
            for statement in (
                "DROP TABLE onboarding_progress",
                "ALTER TABLE onboarding_progress ALTER COLUMN step DROP NOT NULL",
                "ALTER TABLE onboarding_progress DROP CONSTRAINT onboarding_progress_check",
                "GRANT DELETE ON onboarding_progress TO monori_app",
                "ALTER TABLE transactions ALTER COLUMN actual_account_amount SET DEFAULT 0",
            ):
                db.exec_driver_sql(statement)
                with pytest.raises(ValueError):
                    rehearse(db)
                db.rollback()
            with db.begin():
                assert rehearse(db) == "no-op"
                assert db.exec_driver_sql("SELECT * FROM onboarding_progress").all() == [(1, 2, 4, 0, 1)]
            return
        if version == "0048":
            db.exec_driver_sql((migrations / "0049_transaction_amounts.sql").read_text())
        db.exec_driver_sql((migrations / "0050_onboarding_progress.sql").read_text())
        db.exec_driver_sql(grant)
        expected = _catalog(db)
        db.rollback()
        for statement in (
            "ALTER TABLE alembic_version ALTER COLUMN version_num TYPE text",
            "DELETE FROM alembic_version",
            "INSERT INTO alembic_version VALUES ('0050')",
            "UPDATE alembic_version SET version_num='0051'",
            "UPDATE alembic_version SET version_num='0050'",
            "CREATE TABLE onboarding_progress (id BIGINT)",
            (
                "ALTER TABLE transactions ADD COLUMN base_amount TEXT"
                if version == "0048"
                else "ALTER TABLE transactions DROP COLUMN base_amount"
            ),
        ):
            db.exec_driver_sql(statement)
            with pytest.raises(ValueError):
                rehearse(db)
            db.rollback()
        with engine.begin() as blocker:
            blocker.exec_driver_sql("LOCK TABLE alembic_version IN EXCLUSIVE MODE")
            with pytest.raises(DBAPIError, match="lock timeout"), db.begin():
                rehearse(db)

        with pytest.raises(DBAPIError, match="permission denied"), db.begin():
            db.exec_driver_sql("SET LOCAL ROLE monori_app")
            rehearse(db)

        def fail_ddl(connection, cursor, statement, params, context, many):
            if statement.startswith(inject_at):
                cursor.execute("SELECT 1 / 0")

        failures = ["GRANT SELECT, INSERT, UPDATE ON public.onboarding_progress"]
        if version == "0048":
            failures.append("ALTER TABLE transactions ADD COLUMN actual_account_amount")
        for inject_at in failures:
            event.listen(db, "before_cursor_execute", fail_ddl)
            with pytest.raises(DBAPIError, match="division by zero"), db.begin():
                rehearse(db)
            event.remove(db, "before_cursor_execute", fail_ddl)
            with db.begin():
                assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == version
                assert db.exec_driver_sql("SELECT to_regclass('public.onboarding_progress')").scalar() is None
        barrier = Barrier(2, timeout=10)
        actual = []

        def capture(conn, cursor, statement, params, context, many):
            if context.isddl or statement.startswith("GRANT "):
                actual.extend(item.stmt for item in parse_sql(statement))

        def contender():
            with engine.begin() as writer:
                barrier.wait()
                return rehearse(writer)

        event.listen(engine, "before_cursor_execute", capture)
        with ThreadPoolExecutor(max_workers=2) as pool:
            writers = [pool.submit(contender) for _ in range(2)]
            assert sorted(writer.result() for writer in writers) == ["applied", "no-op"]
        assert actual == [
            item.stmt for item in parse_sql(plan(version))
            if isinstance(item.stmt, (ast.AlterTableStmt, ast.CreateStmt, ast.GrantStmt))
        ]
        assert _catalog(db) == expected
    engine.dispose()
    with engine.begin() as fresh:
        assert rehearse(fresh) == "no-op"
        assert _catalog(fresh) == expected
