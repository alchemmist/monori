"""Run only with the disposable cluster fixture in scripts/pgtests/run.sh."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
import pytest
from alembic import command

from monori.server.app.auth import user_by_id
from monori.server.app.db import _alembic_config
from monori.server.app.deps import conn, snapshot
from monori.server.app.importer import tx_hash
from monori.server.app.routers.transactions import RefundBody, link_refund
from monori.server.app.workbook.export import build_workbook
from monori.server.tests.refund_history import add_part_link, seed_refund_history

MIGRATIONS = Path(__file__).resolve().parents[2] / "server/postgres"


@pytest.fixture(
    params=["0036", "0037", "0038", "0039", "0040", "0041", "0042", "0043", "0044", "0045", "0046"]
)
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
    if request.param == "0045":
        with closing(sqlite3.connect(path)) as db:
            original = hashlib.sha256(b"10|2026-01-03|-800|Original").hexdigest()
            db.execute("UPDATE transactions SET import_hash=? WHERE id=3", (original,))
            db.commit()
    if request.param == "0046":
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "INSERT INTO exchange_rates(day,code,rub_per_unit) VALUES('2026-01-03','USD',78.125)"
            )
            db.commit()
    return path


def test_refund_upgrade(pg_target, pg_source):
    with closing(sqlite3.connect(pg_source)) as src:
        target = src.execute("SELECT uid FROM splits WHERE id=6").fetchone()[0]
        version = src.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    with psycopg.connect(pg_target) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (version,)
        if version == "0036":
            db.execute((MIGRATIONS / "0037_refund_parts.sql").read_text())
        if version < "0038":
            db.execute((MIGRATIONS / "0038_transaction_metadata.sql").read_text())
        if version < "0039":
            db.execute((MIGRATIONS / "0039_transaction_rules.sql").read_text())
        if version < "0040":
            db.execute((MIGRATIONS / "0040_announcements.sql").read_text())
        if version < "0041":
            db.execute((MIGRATIONS / "0041_dashboard_layouts.sql").read_text())
        if version < "0042":
            db.execute((MIGRATIONS / "0042_ledger_revision.sql").read_text())
        if version < "0043":
            db.execute((MIGRATIONS / "0043_tracking_accounts.sql").read_text())
        if version < "0044":
            db.execute((MIGRATIONS / "0044_fns_receipts.sql").read_text())
        if version < "0045":
            db.execute((MIGRATIONS / "0045_import_identity.sql").read_text())
        if version == "0045":
            db.execute("UPDATE accounts SET currency=%s WHERE id=10", ("\trub\n",))
            db.execute("UPDATE transactions SET currency=%s WHERE id=3", ("\r\t",))
        if version < "0046":
            db.execute((MIGRATIONS / "0046_transaction_currency.sql").read_text())
            assert db.execute("SELECT currency FROM accounts WHERE id=10").fetchone() == ("RUB",)
        else:
            assert db.execute("SELECT code,rub_per_unit FROM exchange_rates").fetchall() == [
                ("USD", 78.125)
            ]
        db.execute(
            "INSERT INTO accounts (user_id,name,type,off_budget) VALUES (1,'Vault','savings',1)"
        )
        db.execute((MIGRATIONS / "grants/0044.sql").read_text())
        db.execute((MIGRATIONS / "grants/0046.sql").read_text())
        for privilege in ("SELECT", "INSERT", "UPDATE"):
            assert db.execute(
                "SELECT has_table_privilege('monori_app', 'public.exchange_rates', %s)",
                (privilege,),
            ).fetchone() == (True,)
            assert db.execute(
                "SELECT has_table_privilege('monori_app', 'public.fns_receipts', %s)", (privilege,)
            ).fetchone() == (True,)
        db.commit()
        if version == "0036":
            link_refund(4, RefundBody(originalId=3, partUid=target), user_by_id(1))
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0046",)
        assert db.execute("SELECT base_currency FROM users WHERE id=1").fetchone() == ("RUB",)
        if version == "0045":
            assert db.execute("SELECT import_hash FROM transactions WHERE id=3").fetchone() == (
                tx_hash(10, "2026-01-03", -800, "Original", "RUB"),
            )
        assert db.execute(
            "SELECT currency,card,base_amount,hash FROM transactions WHERE id=3"
        ).fetchone() == (
            "RUB",
            "1234" if version >= "0038" else "",
            -800,
            tx_hash(10, "2026-01-03", -800, "", "RUB"),
        )
        for invalid in ("", "   ", "\t", " \r\n\v\f"):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute("UPDATE transactions SET currency=%s WHERE id=3", (invalid,))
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


@pytest.mark.parametrize("pg_source", ["0045"], indirect=True)
@pytest.mark.parametrize(
    ("account_currency", "metadata"), [("usd", "RUB"), ("RUB", " eur "), ("USD", "USD")]
)
def test_refund_upgrade_rejects_ambiguous_currency_history(pg_target, account_currency, metadata):
    with psycopg.connect(pg_target) as db:
        db.execute("UPDATE accounts SET currency=%s WHERE id=10", (account_currency,))
        db.execute("UPDATE transactions SET currency=%s WHERE id=3", (metadata,))
        with (
            pytest.raises(
                psycopg.errors.CheckViolation, match="non-RUB account or transaction currency"
            ) as exc,
            db.transaction(),
        ):
            db.execute((MIGRATIONS / "0046_transaction_currency.sql").read_text())
        assert "Verify statements" in exc.value.diag.message_hint
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0045",)
        assert db.execute("SELECT currency FROM accounts WHERE id=10").fetchone() == (
            account_currency,
        )
        assert db.execute("SELECT currency,card,hash FROM transactions WHERE id=3").fetchone() == (
            metadata,
            "1234",
            "receipt",
        )
        assert not db.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_schema='public'"
            " AND column_name IN ('base_amount','base_currency')"
        ).fetchone()
