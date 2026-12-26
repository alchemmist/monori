# Copyright (c) 2026
import pathlib
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config

import monori.server.app.db as dbmod
from monori.server.app.db import LEGACY_REVISIONS, SCHEMA_PATH, _alembic_config, connect
from monori.server.app.importer import tx_hash
from monori.server.tests.refund_history import add_part_link, seed_refund_history

if TYPE_CHECKING:
    from collections.abc import Callable

HEAD = "0047"
assert LEGACY_REVISIONS[-1] == "0006"

OLD_SCHEMA = """
CREATE TABLE category_groups (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, sort INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('income', 'expense'))
);
CREATE TABLE categories (
  id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES category_groups(id),
  name TEXT NOT NULL UNIQUE, keywords TEXT NOT NULL DEFAULT '',
  sort INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE transactions (
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, amount INTEGER NOT NULL,
  description TEXT NOT NULL DEFAULT '', bank_category TEXT NOT NULL DEFAULT '',
  mcc TEXT NOT NULL DEFAULT '',
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  comment TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'import'
);
CREATE TABLE budgets (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  year INTEGER NOT NULL, month INTEGER NOT NULL, amount INTEGER NOT NULL,
  PRIMARY KEY (category_id, year, month)
);
"""


def _make_old_db(path: pathlib.Path) -> None:
    old = sqlite3.connect(path)
    old.executescript(OLD_SCHEMA)
    old.execute(
        "INSERT INTO transactions (id, date, amount, description, hash) VALUES "
        "(1, '2026-01-01T00:00:00', -100, 'a', 'h1'),"
        "(2, '2026-01-02T00:00:00', -200, 'b', 'h2')",
    )
    old.commit()
    old.close()


def _row(conn: sqlite3.Connection, sql: str) -> sqlite3.Row:
    row = conn.execute(sql).fetchone()
    assert row is not None
    assert isinstance(row, sqlite3.Row)
    return row


def _int_scalar(conn: sqlite3.Connection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, int)
    return value


def _str_scalar(conn: sqlite3.Connection, sql: str) -> str:
    row = conn.execute(sql).fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, str)
    return value


def _revision(conn: sqlite3.Connection) -> str:
    return _str_scalar(conn, "SELECT version_num FROM alembic_version")


def test_migration_backfills_existing_transactions(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "old.db"
    _make_old_db(db_path)

    conn = connect(db_path)
    try:
        accounts = conn.execute("SELECT id, name FROM accounts").fetchall()
        assert [a["name"] for a in accounts] == ["T-Bank"]
        default_id = accounts[0]["id"]
        assert isinstance(default_id, int)

        rows = conn.execute("SELECT id, account_id, transfer_id FROM transactions").fetchall()
        assert len(rows) == 2
        assert all(r["account_id"] == default_id for r in rows)
        assert all(r["transfer_id"] is None for r in rows)

        cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(transactions)")}
        assert cols["account_id"]["notnull"] == 1

        icon_row = conn.execute("SELECT icon FROM accounts WHERE id=?", (default_id,)).fetchone()
        assert icon_row is not None
        icon = icon_row["icon"]
        assert isinstance(icon, str)
        assert icon == "wallet"
        acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        assert {"color", "icon_image"} <= acct_cols

        assert _revision(conn) == HEAD
    finally:
        conn.close()


def test_migration_is_idempotent(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "old.db"
    _make_old_db(db_path)
    connect(db_path).close()
    conn = connect(db_path)
    try:
        assert _int_scalar(conn, "SELECT COUNT(*) FROM accounts") == 1
        assert _int_scalar(conn, "SELECT COUNT(*) FROM transactions") == 2
        assert _revision(conn) == HEAD
    finally:
        conn.close()


def test_fresh_db_is_created_from_schema_sql(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "fresh.db"
    conn = connect(db_path)
    try:
        tables = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "category_groups",
            "categories",
            "accounts",
            "transactions",
            "splits",
            "budgets",
            "bank_connections",
            "import_batches",
            "users",
            "exchange_rates",
        } <= tables
        assert _int_scalar(conn, "SELECT COUNT(*) FROM accounts") == 0
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(transactions)")}
        assert {"account_id", "transfer_id", "batch_id"} <= cols
        acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        assert "user_id" in acct_cols
        assert _revision(conn) == HEAD
    finally:
        conn.close()


def test_bootstrap_recovers_after_schema_creation_before_stamp(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "interrupted.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(SCHEMA_PATH.read_text())
    raw.commit()
    raw.close()
    real_stamp = command.stamp
    attempts = 0

    def interrupted_stamp(cfg: Config, revision: str) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            message = "injected interruption"
            raise RuntimeError(message)
        real_stamp(cfg, revision)

    monkeypatch.setattr(command, "stamp", interrupted_stamp)
    with pytest.raises(RuntimeError, match="injected interruption"):
        connect(db_path)

    conn = connect(db_path)
    try:
        assert _revision(conn) == HEAD
    finally:
        conn.close()


def test_explicit_sqlite_upgrade_is_isolated_from_postgres(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "postgresql://localhost/monori"
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    path = tmp_path / "restore.db"
    _make_old_db(path)
    with patch.object(dbmod, "Connection") as postgres:
        with closing(connect(path)) as restored:
            assert _revision(restored) == HEAD
        postgres.assert_not_called()
        assert connect() is postgres.return_value
        postgres.assert_called_once_with(url)


@pytest.mark.parametrize("before_rates", [False, True])
def test_adopting_unstamped_schema_clears_only_live_transfer_categories(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    before_rates: bool,
) -> None:
    path = tmp_path / "unstamped.db"
    raw = sqlite3.connect(path)
    try:
        raw.executescript(SCHEMA_PATH.read_text())
        if before_rates:
            raw.executescript(
                "DROP TABLE exchange_rates; ALTER TABLE users DROP COLUMN base_currency;"
            )
        else:
            raw.execute("INSERT INTO exchange_rates VALUES ('2026-01-03','USD',80.25,'manual')")
        raw.executescript("""
            INSERT INTO accounts (id,name) VALUES (10,'Cash'),(11,'Vault');
            INSERT INTO transactions (id,date,amount,account_id,category_id,transfer_id,hash)
            VALUES (1,'2026-01-03',-100,10,1,'legacy','out'),
                   (2,'2026-01-03',100,11,NULL,'legacy','in'),
                   (3,'2026-01-04',-50,10,1,NULL,'purchase');
            INSERT INTO transfers (id,user_id,out_tx_id,in_tx_id,out_category_id,created_at)
            VALUES ('legacy',1,1,2,2,'2026-01-03');
        """)
    finally:
        raw.close()

    def fail_stamp(_cfg: Config, _revision: str) -> None:
        message = "injected stamp failure"
        raise RuntimeError(message)

    with monkeypatch.context() as patch:
        patch.setattr(command, "stamp", fail_stamp)
        with pytest.raises(RuntimeError, match="injected stamp failure"):
            connect(path)
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT category_id FROM transactions WHERE id=1").fetchone() == (1,)
        assert raw.execute("SELECT out_category_id FROM transfers").fetchone() == (2,)
    finally:
        raw.close()
    conn = connect(path)
    try:
        assert _revision(conn) == HEAD
        assert _int_scalar(conn, "SELECT count(*) FROM exchange_rates") == (
            0 if before_rates else 1
        )
        assert [
            row[0] for row in conn.execute("SELECT category_id FROM transactions ORDER BY id")
        ] == [
            None,
            None,
            1,
        ]
        assert conn.execute("SELECT out_category_id FROM transfers").fetchone()[0] == 2
    finally:
        conn.close()


@pytest.mark.parametrize(
    "alteration",
    [
        "DROP INDEX idx_users_email_canonical",
        "DROP TABLE exchange_rates",
        "ALTER TABLE users DROP COLUMN base_currency",
        "DROP INDEX idx_rates_code; CREATE INDEX idx_rates_code ON exchange_rates(day,code)",
        (
            "DROP TABLE exchange_rates; ALTER TABLE users DROP COLUMN base_currency;"
            " DROP INDEX idx_users_email_canonical"
        ),
    ],
)
def test_bootstrap_rejects_incompatible_unstamped_schema(
    tmp_path: pathlib.Path, alteration: str
) -> None:
    db_path = tmp_path / "missing-index.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(SCHEMA_PATH.read_text())
    raw.executescript(alteration)
    raw.commit()
    raw.close()

    with pytest.raises(RuntimeError, match="incompatible schema metadata"):
        connect(db_path)


def test_schema_signature_preserves_columns_foreign_keys_and_objects() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE parent(id INTEGER PRIMARY KEY AUTOINCREMENT);"
        "CREATE TABLE child(id INTEGER, parent_id INTEGER REFERENCES parent(id));"
        "CREATE INDEX idx_child_parent ON child(parent_id);"
        "CREATE TABLE unrelated(id INTEGER PRIMARY KEY);"
    )
    try:
        signature = vars(dbmod)["_schema_signature"](conn, {"parent", "child", "sqlite_sequence"})
    finally:
        conn.close()

    assert signature == {
        "parent": (("id", "INTEGER", 0, None, 1),),
        "sqlite_sequence": (("name", "", 0, None, 0), ("seq", "", 0, None, 0)),
        "child": (
            ("id", "INTEGER", 0, None, 0),
            ("parent_id", "INTEGER", 0, None, 0),
            (0, 0, "parent", "parent_id", "id", "NO ACTION", "NO ACTION", "NONE"),
        ),
        "__objects__": (
            (
                "index",
                "idx_child_parent",
                "child",
                "CREATE INDEX idx_child_parent ON child(parent_id)",
            ),
            (
                "table",
                "child",
                "child",
                "CREATE TABLE child(id INTEGER, parent_id INTEGER REFERENCES parent(id))",
            ),
            (
                "table",
                "parent",
                "parent",
                "CREATE TABLE parent(id INTEGER PRIMARY KEY AUTOINCREMENT)",
            ),
        ),
    }


def test_legacy_adoption_stamps_the_matching_revision(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamped: list[str] = []
    upgraded: list[str] = []
    monkeypatch.setattr(command, "stamp", lambda _cfg, revision: stamped.append(revision))
    monkeypatch.setattr(command, "upgrade", lambda _cfg, revision: upgraded.append(revision))
    monkeypatch.setattr(dbmod, "_current_schema_signature", lambda **_: {"current": ()})

    vars(dbmod)["_adopt_unversioned"](tmp_path / "legacy.db", Config(), {"transactions"}, 2)

    assert stamped == [LEGACY_REVISIONS[2]]
    assert upgraded == ["head"]


def test_category_name_migration_resolves_existing_group_duplicates(
    tmp_path: pathlib.Path,
) -> None:
    db_path = tmp_path / "duplicate-categories.db"
    connect(db_path).close()
    cfg = _alembic_config(db_path)
    command.downgrade(cfg, "0019")
    raw = sqlite3.connect(db_path)
    group_id = raw.execute(
        "INSERT INTO category_groups (name, sort, type_id)"
        " VALUES ('Home', 1, (SELECT id FROM category_group_types WHERE type='expense'))"
    ).lastrowid
    assert group_id is not None
    raw.execute(
        "INSERT INTO categories (group_id, name, sort) VALUES (?, 'Other', 1)",
        (group_id,),
    )
    raw.execute(
        "INSERT INTO categories (group_id, name, sort) VALUES (?, 'Other', 2)",
        (group_id,),
    )
    raw.commit()
    raw.close()

    command.upgrade(cfg, "head")

    raw = sqlite3.connect(db_path)
    try:
        names = [
            row[0]
            for row in raw.execute(
                "SELECT name FROM categories WHERE group_id=? ORDER BY id",
                (group_id,),
            )
        ]
        assert names == ["Other", "Other (2)"]
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO categories (group_id, name, sort) VALUES (?, 'Other', 3)",
                (group_id,),
            )
    finally:
        raw.close()


@pytest.mark.parametrize("user_version", [-1, len(LEGACY_REVISIONS), 999])
def test_unknown_legacy_user_version_is_rejected_without_changes(
    tmp_path: pathlib.Path,
    user_version: int,
) -> None:
    db_path = tmp_path / "unknown.db"
    _make_old_db(db_path)
    raw = sqlite3.connect(db_path)
    raw.execute(f"PRAGMA user_version={user_version}")
    raw.commit()
    before = raw.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    raw.close()

    with pytest.raises(RuntimeError, match="unsupported legacy database user_version"):
        connect(db_path)

    raw = sqlite3.connect(db_path)
    try:
        assert raw.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == before
        assert "alembic_version" not in {
            row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        raw.close()


@dataclass(frozen=True, order=True)
class SchemaColumn:
    name: str
    type: str
    not_null: int
    default: str | None
    primary_key: bool


@dataclass(frozen=True)
class TableShape:
    columns: list[SchemaColumn]
    indexes: list[str]


def _describe(db_path: pathlib.Path) -> dict[str, TableShape]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables = sorted(
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if r["name"] != "alembic_version" and not r["name"].startswith("sqlite_")
        )
        shape: dict[str, TableShape] = {}
        for t in tables:
            cols = sorted(
                SchemaColumn(
                    name=r["name"],
                    type=r["type"].upper(),
                    not_null=r["notnull"],
                    default=r["dflt_value"],
                    primary_key=bool(r["pk"]),
                )
                for r in conn.execute(f"PRAGMA table_info({t})")
            )
            indexes = sorted(
                r["name"]
                for r in conn.execute(f"PRAGMA index_list({t})")
                if not r["name"].startswith("sqlite_")
            )
            shape[t] = TableShape(cols, indexes)
        return shape
    finally:
        conn.close()


def test_schema_sql_matches_migration_chain(tmp_path: pathlib.Path) -> None:
    fresh = tmp_path / "fresh.db"
    connect(fresh).close()

    chained = tmp_path / "chained.db"
    command.upgrade(_alembic_config(chained), "head")

    assert _describe(fresh) == _describe(chained)
    triggers = (
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name GLOB '*_assign_uid'"
    )
    with sqlite3.connect(fresh) as installed, sqlite3.connect(chained) as upgraded:
        generated = dict(installed.execute(triggers))
        assert len(generated) == 11
        assert generated == dict(upgraded.execute(triggers))
    installed.close()
    upgraded.close()


def test_migration_0011_backfills_and_enforces_canonical(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v6.db"
    command.upgrade(_alembic_config(db_path), "0006")
    raw = sqlite3.connect(db_path)
    raw.execute(
        "INSERT INTO users (email, password_hash, created_at)"
        " VALUES ('a.n.ton+shop@gmail.com', 'h', 't')",
    )
    raw.commit()
    raw.close()

    conn = connect(db_path)
    try:
        assert _revision(conn) == HEAD
        canon = _str_scalar(conn, "SELECT email_canonical FROM users")
        assert canon == "anton@gmail.com"

        try:
            conn.execute(
                "INSERT INTO users (email, email_canonical, password_hash, created_at)"
                " VALUES ('anton@gmail.com', 'anton@gmail.com', 'h', 't')",
            )
            msg = "canonical alias collision was accepted"
            raise AssertionError(msg)
        except sqlite3.IntegrityError:
            pass
    finally:
        conn.close()


def test_migration_0011_reports_canonical_collisions(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v6.db"
    command.upgrade(_alembic_config(db_path), "0006")
    raw = sqlite3.connect(db_path)
    raw.execute(
        "INSERT INTO users (email, password_hash, created_at) VALUES"
        " ('anton@gmail.com', 'h', 't'), ('an.ton@gmail.com', 'h', 't')",
    )
    raw.commit()
    raw.close()

    with pytest.raises(Exception, match="merge these first"):
        connect(db_path).close()


def test_blank_email_canonical_is_rejected(tmp_path: pathlib.Path) -> None:
    builders: tuple[tuple[str, Callable[[pathlib.Path], None]], ...] = (
        ("fresh.db", lambda p: connect(p).close()),
        ("chained.db", lambda p: command.upgrade(_alembic_config(p), "head")),
    )
    for name, builder in builders:
        path = tmp_path / name
        builder(path)
        raw = sqlite3.connect(path)
        try:
            try:
                raw.execute(
                    "INSERT INTO users (email, password_hash, created_at)"
                    " VALUES ('u@e.co', 'h', 't')",
                )
                msg = f"{name}: blank email_canonical on insert was accepted"
                raise AssertionError(msg)
            except sqlite3.IntegrityError:
                pass

            raw.execute(
                "INSERT INTO users (email, email_canonical, password_hash, created_at)"
                " VALUES ('v@e.co', 'v@e.co', 'h', 't')",
            )
            try:
                raw.execute("UPDATE users SET email_canonical = '' WHERE email = 'v@e.co'")
                msg = f"{name}: blank email_canonical on update was accepted"
                raise AssertionError(msg)
            except sqlite3.IntegrityError:
                pass
        finally:
            raw.close()


def test_migration_0011_reports_blank_backfill(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v6.db"
    command.upgrade(_alembic_config(db_path), "0006")
    raw = sqlite3.connect(db_path)
    raw.execute("INSERT INTO users (email, password_hash, created_at) VALUES ('', 'h', 't')")
    raw.commit()
    raw.close()

    with pytest.raises(Exception, match="fix their address first"):
        connect(db_path).close()


def test_migration_0012_rehashes_with_account_scope(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v11.db"
    command.upgrade(_alembic_config(db_path), "0011")
    raw = sqlite3.connect(db_path)
    raw.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    raw.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort) VALUES"
        " (1, 'A', 'card', 'RUB', 1), (1, 'B', 'card', 'RUB', 2)",
    )

    raw.execute(
        "INSERT INTO transactions (date, amount, description, account_id, hash) VALUES"
        " ('2026-01-01T00:00:00', -100, 'coffee', 1, 'old'),"
        " ('2026-01-01T00:00:00', -100, 'coffee', 2, 'old')",
    )
    raw.commit()
    raw.close()

    conn = connect(db_path)
    try:
        assert _revision(conn) == HEAD
        rows = conn.execute(
            "SELECT account_id, hash FROM transactions ORDER BY account_id",
        ).fetchall()
        hashes: dict[int, str] = {}
        for row in rows:
            account_id = row["account_id"]
            row_hash = row["hash"]
            assert isinstance(account_id, int)
            assert isinstance(row_hash, str)
            hashes[account_id] = row_hash
        assert hashes[1] == tx_hash(1, "2026-01-01T00:00:00", -100, "coffee")
        assert hashes[2] == tx_hash(2, "2026-01-01T00:00:00", -100, "coffee")
        assert hashes[1] != hashes[2]
    finally:
        conn.close()


def test_legacy_intermediate_user_version_is_adopted(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v1.db"
    command.upgrade(_alembic_config(db_path), "0002")
    raw = sqlite3.connect(db_path)
    raw.execute("DROP TABLE alembic_version")
    raw.execute("PRAGMA user_version = 1")
    raw.commit()
    raw.close()

    conn = connect(db_path)
    try:
        assert _revision(conn) == HEAD
        assert _int_scalar(conn, "SELECT COUNT(*) FROM accounts") == 1
        acct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)")}
        assert {"icon", "color", "icon_image"} <= acct_cols
        tables = {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"bank_connections", "import_batches", "users"} <= tables
    finally:
        conn.close()


def test_upgrade_assigns_orphans_to_earliest_user(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "v6.db"
    command.upgrade(_alembic_config(db_path), "0006")
    raw = sqlite3.connect(db_path)
    raw.execute("INSERT INTO users (email, password_hash, created_at) VALUES ('a@b.co', 'h', 't')")
    raw.execute(
        "INSERT INTO accounts (name, type, currency, sort) VALUES ('Old', 'card', 'RUB', 1)",
    )
    raw.execute("INSERT INTO category_groups (name, sort, kind) VALUES ('G', 1, 'expense')")
    raw.commit()
    raw.close()

    conn = connect(db_path)
    try:
        uid = _int_scalar(conn, "SELECT MIN(id) FROM users")
        assert _int_scalar(conn, "SELECT user_id FROM accounts") == uid
        assert _int_scalar(conn, "SELECT user_id FROM category_groups") == uid
    finally:
        conn.close()


def test_concurrent_first_connects_bootstrap_once(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "race.db"
    calls: list[int] = []
    real_stamp = command.stamp

    def counted_bootstrap_call(cfg: Config, revision: str) -> None:
        calls.append(1)
        time.sleep(0.05)
        real_stamp(cfg, revision)

    monkeypatch.setattr(command, "stamp", counted_bootstrap_call)
    threads = [threading.Thread(target=lambda: connect(db_path).close()) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1


def test_default_account_fields(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "old.db"
    _make_old_db(db_path)
    conn = connect(db_path)
    try:
        a = _row(
            conn,
            "SELECT name, type, currency, sort, icon, color, icon_image FROM accounts",
        )
        assert a["name"] == "T-Bank"
        assert a["type"] == "card"
        assert a["currency"] == "RUB"
        assert a["sort"] == 1
        assert a["icon"] == "wallet"
        assert a["color"] == "#5b6472"
        assert a["icon_image"] is None
    finally:
        conn.close()


def test_new_account_gets_column_defaults(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "fresh.db"
    conn = connect(db_path)
    try:
        conn.execute("INSERT INTO accounts (name) VALUES ('Extra')")
        a = _row(
            conn,
            "SELECT type, currency, sort, archived, opening_balance, icon, color, icon_image"
            " FROM accounts WHERE name='Extra'",
        )
        assert a["type"] == "other"
        assert a["currency"] == "RUB"
        assert a["sort"] == 0
        assert a["archived"] == 0
        assert a["opening_balance"] == 0
        assert a["icon"] == "wallet"
        assert a["color"] == "#5b6472"
        assert a["icon_image"] is None
    finally:
        conn.close()


def test_connection_conversion_to_user_level(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "conv.db"
    command.upgrade(_alembic_config(db_path), "0007")
    c = sqlite3.connect(db_path)
    c.execute("INSERT INTO users (email, password_hash, created_at) VALUES ('u@e.co', 'h', 't')")
    c.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (1, 'Card', 'card', 'RUB', 1)",
    )
    acct_id = _int_scalar(c, "SELECT id FROM accounts WHERE name='Card'")
    c.execute(
        "INSERT INTO bank_connections (account_id, bank, kind, status, created_at, updated_at)"
        " VALUES (?, 'tbank', 'playwright', 'connected', 't1', 't2')",
        (acct_id,),
    )
    c.commit()
    c.close()

    command.upgrade(_alembic_config(db_path), "head")
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    conn_row = _row(c, "SELECT * FROM bank_connections")
    assert conn_row["user_id"] == 1
    conn_cols = conn_row.keys()
    assert "account_id" not in conn_cols
    acct = _row(c, "SELECT connection_id, bank_ref FROM accounts WHERE name='Card'")
    assert acct["connection_id"] == conn_row["id"]
    assert acct["bank_ref"] == ""
    c.close()


def test_oidc_subject_is_scoped_to_issuer(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "oidc.db"
    command.upgrade(_alembic_config(db_path), "head")
    c = connect(db_path)
    try:
        for uid in (1, 2):
            email = f"user{uid}@example.org"
            c.execute(
                "INSERT INTO users (id, email, email_canonical, password_hash, created_at)"
                " VALUES (?, ?, ?, 'unused', '2026-01-01')",
                (uid, email, email),
            )
        insert = "INSERT INTO oidc_identities (issuer, subject, user_id) VALUES (?, '123', ?)"
        c.execute(insert, ("https://first.example", 1))
        c.execute(insert, ("https://second.example", 2))
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(insert, ("https://first.example", 2))
        c.execute("DELETE FROM users WHERE id=1")
        assert c.execute("SELECT user_id FROM oidc_identities").fetchone()[0] == 2
    finally:
        c.close()


def test_0024_does_not_infer_coverage_from_legacy_sync(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "legacy.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0023")
    with sqlite3.connect(path) as old:
        old.execute(
            "INSERT INTO bank_connections(bank,kind,last_sync,created_at,updated_at)"
            " VALUES ('bank','fake','2024-01-01','t','t')"
        )
    old.close()
    command.upgrade(cfg, "head")
    c = connect(path)
    try:
        assert _int_scalar(c, "SELECT COUNT(*) FROM sync_coverage") == 0
        assert _str_scalar(c, "SELECT last_sync FROM bank_connections") == "2024-01-01"
    finally:
        c.close()
    command.downgrade(cfg, "0023")
    command.upgrade(cfg, "head")


def test_0026_preserves_unversioned_receipts(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "receipts.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0025")
    with sqlite3.connect(path) as old:
        old.executescript("""
INSERT INTO users (email,email_canonical,password_hash,created_at)
VALUES ('a@b.c','a@b.c','h','t');
INSERT INTO bank_connections(user_id,bank,kind,created_at,updated_at)
VALUES (1,'bank','fake','t','t');
INSERT INTO accounts(user_id,name,connection_id) VALUES(1,'Card',1);
INSERT INTO sync_receipts VALUES('attempt',1,1,1,'t','{}');
""")
    old.close()
    command.upgrade(cfg, "head")
    c = connect(path)
    try:
        assert _int_scalar(c, "SELECT COUNT(*) FROM sync_sources") == 0
        assert _int_scalar(c, "SELECT COUNT(*) FROM sync_receipts WHERE generation IS NULL") == 1
        assert _str_scalar(c, "SELECT attempt_id FROM sync_receipts") == "attempt"
    finally:
        c.close()
    command.downgrade(cfg, "0025")
    command.upgrade(cfg, "head")


def test_0032_downgrade_disarms_pending_retry(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "schedules.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0031")
    with sqlite3.connect(path) as old:
        old.executescript("""
INSERT INTO users (email,email_canonical,password_hash,created_at)
VALUES ('a@b.c','a@b.c','h','t');
INSERT INTO bank_connections(user_id,bank,kind,created_at,updated_at)
VALUES (1,'bank','fake','t','t');
INSERT INTO sync_schedules VALUES (1,1,'scope','UTC',6,100,'key','scheduled',1);
""")
    old.close()
    command.upgrade(cfg, "0032")
    with sqlite3.connect(path) as current:
        assert current.execute("SELECT retry_count,enabled FROM sync_schedules").fetchone() == (
            0,
            1,
        )
        current.execute("UPDATE sync_schedules SET retry_count=1,outcome='retry_wait'")
    current.close()
    command.downgrade(cfg, "0031")
    with sqlite3.connect(path) as prior:
        assert prior.execute("SELECT outcome,enabled FROM sync_schedules").fetchone() == (
            "failed",
            0,
        )
    prior.close()


def test_0033_preserves_linked_refunds_and_rejects_mismatches(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "sign.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0032")
    with sqlite3.connect(path) as old:
        old.executescript("""
INSERT INTO accounts (id,name) VALUES (10,'Card');
INSERT INTO category_groups (id,name,sort,type_id) VALUES (10,'Food',0,2),(11,'Inflow',1,1);
INSERT INTO categories (id,group_id,name) VALUES (10,10,'Cafe'),(11,11,'Salary');
INSERT INTO transactions (id,date,amount,category_id,account_id,hash) VALUES
    (1,'2026-01-01',-100,10,10,'a'),(2,'2026-01-02',50,10,10,'b'),
    (3,'2026-01-03',100,10,10,'c'),(4,'2026-01-04',-50,11,10,'d');
INSERT INTO refund_links VALUES (2,1);
INSERT INTO splits (transaction_id,category_id,amount) VALUES (3,10,100);
""")
    old.close()
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        categories = db.execute("SELECT category_id FROM transactions ORDER BY id").fetchall()
        assert categories == [(10,), (10,), (10,), (11,)]
        assert db.execute("SELECT category_id FROM splits").fetchall() == [(10,)]
        db.execute("UPDATE transactions SET category_id=11,amount=-50,comment='ok' WHERE id=4")
        db.execute("UPDATE splits SET category_id=11")
        db.execute("UPDATE transactions SET category_id=10 WHERE id=4")
        for statement in (
            "UPDATE transactions SET category_id=11 WHERE id=4",
            "UPDATE transactions SET amount=100 WHERE id=1",
            "UPDATE categories SET group_id=11 WHERE id=10",
            "UPDATE category_groups SET type_id=2 WHERE id=11",
            "UPDATE splits SET category_id=10",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="category sign mismatch"):
                db.execute(statement)
        db.execute("DELETE FROM transactions WHERE id=1")
        assert db.execute("SELECT category_id FROM transactions WHERE id=2").fetchone() == (None,)
    db.close()
    command.downgrade(cfg, "0032")


@pytest.mark.parametrize("upgrade", [False, True])
def test_uuid_backfill_and_insert_defaults(tmp_path: pathlib.Path, *, upgrade: bool) -> None:
    path = tmp_path / "ledger.db"
    if upgrade:
        command.upgrade(_alembic_config(path), "0034")
        with sqlite3.connect(path) as old:
            old.execute("INSERT INTO accounts(name) VALUES ('original')")
        old.close()
    db = connect(path)
    try:
        if upgrade:
            name, uid = db.execute(
                "SELECT name, uid FROM accounts WHERE name='original'"
            ).fetchone()
            assert name == "original"
            assert UUID(uid).version == 7
        db.execute("INSERT INTO accounts(name) VALUES ('second'), ('third')")
        ids = [UUID(row[0]) for row in db.execute("SELECT uid FROM accounts")]
        assert len(set(ids)) == len(ids)
        assert all(key.version == 7 for key in ids)
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            db.execute("INSERT INTO accounts(name, uid) VALUES ('bad', NULL)")
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            db.execute("UPDATE accounts SET uid=NULL")
    finally:
        db.close()


def test_0037_preserves_whole_links_and_blocks_lossy_downgrade(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "refunds.db"
    cfg = _alembic_config(path)
    target = seed_refund_history(path)
    command.upgrade(cfg, "0037")
    add_part_link(path, target)
    with pytest.raises(RuntimeError, match="Unlink split refunds"):
        command.downgrade(cfg, "0036")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0037",)
        assert db.execute(
            "SELECT refund_tx_id,original_tx_id,part_uid FROM refund_links ORDER BY refund_tx_id"
        ).fetchall() == [(2, 1, None), (4, 3, target)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        db.execute("DELETE FROM refund_links WHERE refund_tx_id=4")
        db.commit()
    command.downgrade(cfg, "0036")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM refund_links").fetchall() == [(2, 1)]
        assert db.execute("SELECT uid FROM splits WHERE id=6").fetchone() == (target,)
        assert db.execute("SELECT category_id FROM transactions WHERE id=2").fetchone() == (1,)


def test_0040_blocks_lossy_downgrade(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "inbox.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0040")
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "INSERT INTO announcements(id,title,message,sent_at) VALUES('a','title','message',1)"
        )
        db.commit()
    with pytest.raises(RuntimeError, match="Archive and remove announcements"):
        command.downgrade(cfg, "0039")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id FROM announcements").fetchall() == [("a",)]
        db.execute("DELETE FROM announcements")
        db.commit()
    command.downgrade(cfg, "0039")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0039"
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('announcements','announcement_inbox')"
        ).fetchall()


def test_0040_keeps_user_keys_and_never_reuses_deleted_ids(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "existing.db"
    cfg = _alembic_config(path)
    seed_refund_history(path)
    command.upgrade(cfg, "0039")
    with closing(sqlite3.connect(path)) as db:
        user = db.execute("SELECT id, uid, email FROM users WHERE id=1").fetchone()
    command.upgrade(cfg, "0040")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT id, uid, email FROM users WHERE id=1").fetchone() == user
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        insert = (
            "INSERT INTO users(email,email_canonical,password_hash,created_at) VALUES(?,?,'h','t')"
        )
        old = db.execute(insert, ("old@example.com", "old@example.com")).lastrowid
        db.execute("DELETE FROM users WHERE id=?", (old,))
        new = db.execute(insert, ("new@example.com", "new@example.com")).lastrowid
        assert new != old
        assert db.execute("SELECT uid FROM users WHERE id=?", (new,)).fetchone()[0]


def test_0041_blocks_lossy_downgrade(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "dashboard.db"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0041")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO dashboard_layouts VALUES (1, 3, '[]')")
        db.commit()
    with pytest.raises(RuntimeError, match="Archive and remove dashboard layouts"):
        command.downgrade(cfg, "0040")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT revision FROM dashboard_layouts").fetchall() == [(3,)]
        db.execute("DELETE FROM dashboard_layouts")
        db.commit()
    command.downgrade(cfg, "0040")


def test_fns_receipts_block_lossy_downgrade(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "receipts.db"
    _make_old_db(path)
    with closing(connect(path)) as db:
        assert _revision(db) == HEAD
        db.execute(
            "INSERT INTO users(id,email,email_canonical,password_hash,created_at) "
            "VALUES (1,'a@example.com','a@example.com','test','2026-01-01')"
        )
        db.execute(
            "INSERT INTO fns_receipts(user_id, receipt_id, metadata, manual) "
            "VALUES (1, 'receipt', '{}', 1)"
        )
        db.commit()
    cfg = _alembic_config(path)
    with pytest.raises(RuntimeError, match="Archive and remove FNS receipts"):
        command.downgrade(cfg, "0043")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0044"
        assert db.execute("SELECT receipt_id, manual FROM fns_receipts").fetchall() == [
            ("receipt", 1)
        ]
        db.execute("DELETE FROM fns_receipts")
        db.commit()
    command.downgrade(cfg, "0043")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0043"
        assert "off_budget" in {row[1] for row in db.execute("PRAGMA table_info(accounts)")}
        assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name='fns_receipts'").fetchone()


def test_ledger_revision_downgrade_removes_only_the_marker(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "ledger.sqlite"
    cfg = _alembic_config(path)
    command.upgrade(cfg, "0042")
    command.downgrade(cfg, "0041")
    with closing(sqlite3.connect(path)) as db:
        assert "ledger_revision" not in {row[1] for row in db.execute("PRAGMA table_info(users)")}
        assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name GLOB 'ledger_*'").fetchall()
    command.upgrade(cfg, "0042")


def test_0039_blocks_lossy_downgrade(tmp_path: pathlib.Path) -> None:
    """Converted keywords have no other persisted source."""
    path = tmp_path / "rules.db"
    cfg = _alembic_config(path)
    seed_refund_history(path)
    command.upgrade(cfg, "0039")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO transaction_rules VALUES(1,1,?)", ('{"revision":1,"rules":[]}',))
        db.commit()
    with pytest.raises(RuntimeError, match="Archive and remove transaction rules"):
        command.downgrade(cfg, "0038")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT revision FROM transaction_rules").fetchall() == [(1,)]
        db.execute("DELETE FROM transaction_rules")
        db.commit()
    command.downgrade(cfg, "0038")


def test_import_identity_backfill(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "imports.db"
    _make_old_db(path)
    with closing(connect(path)) as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM transactions "
                "WHERE import_account_id=account_id AND import_hash=hash"
            ).fetchone()[0]
            == 2
        )
        db.execute("UPDATE transactions SET hash='edited' WHERE id=1")
        db.commit()
    with pytest.raises(RuntimeError, match="Archive changed CSV identities"):
        command.downgrade(_alembic_config(path), "0044")


@pytest.mark.parametrize("upgrade", [False, True])
def test_0047_currency_storage(tmp_path: pathlib.Path, *, upgrade: bool) -> None:
    path = tmp_path / "currency.db"
    if upgrade:
        seed_refund_history(path)
        command.upgrade(_alembic_config(path), "0046")
        with closing(sqlite3.connect(path)) as old:
            old.executescript("""
                UPDATE accounts SET currency=' usd ', off_budget=1 WHERE id=10;
                UPDATE transactions SET currency='EUR',hash='edited' WHERE id=1;
            """)
            revision = _int_scalar(old, "SELECT ledger_revision FROM users")
    with closing(connect(path)) as db:
        if upgrade:
            assert _str_scalar(db, "SELECT base_currency FROM users WHERE id=1") == "RUB"
            assert _int_scalar(db, "SELECT ledger_revision FROM users") == revision
            assert tuple(_row(db, "SELECT currency,off_budget FROM accounts WHERE id=10")) == (
                " usd ",
                1,
            )
            assert tuple(
                _row(db, "SELECT currency,amount,hash,import_hash FROM transactions WHERE id=1")
            ) == ("EUR", -500, "edited", "purchase")
        db.execute(
            "INSERT INTO users (email,email_canonical,password_hash,created_at)"
            " VALUES ('new@example.org','new@example.org','hash','2026-01-01')"
        )
        assert (
            _str_scalar(db, "SELECT base_currency FROM users WHERE email='new@example.org'")
            == "RUB"
        )
        assert _int_scalar(db, "SELECT count(*) FROM exchange_rates") == 0
        db.execute(
            "INSERT INTO exchange_rates (day,code,rub_per_unit) VALUES"
            " ('2026-01-01','USD',80.123456789),('2026-01-01','EUR',95),('2026-01-02','USD',81)"
        )
        assert tuple(
            _row(db, "SELECT rub_per_unit,source FROM exchange_rates WHERE code='EUR'")
        ) == (95.0, "cbr")
        assert [r[2] for r in db.execute("PRAGMA index_info(idx_rates_code)")] == ["code", "day"]
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute("INSERT INTO exchange_rates VALUES ('2026-01-01','USD',75,'manual')")


@pytest.mark.parametrize(
    "write",
    [
        "UPDATE users SET base_currency='EUR'",
        "INSERT INTO exchange_rates VALUES ('2026-01-01','USD',75,'manual')",
    ],
)
def test_0047_downgrade_protects_currency_data(tmp_path: pathlib.Path, write: str) -> None:
    path = tmp_path / "currency.db"
    seed_refund_history(path)
    config = _alembic_config(path)
    command.upgrade(config, "0047")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(write)
    with pytest.raises(RuntimeError, match="before downgrading to 0046"):
        command.downgrade(config, "0046")
    with closing(sqlite3.connect(path)) as db, db:
        assert _revision(db) == "0047"
        assert (
            _int_scalar(db, "SELECT count(*) FROM exchange_rates")
            + _int_scalar(db, "SELECT count(*) FROM users WHERE base_currency <> 'RUB'")
            == 1
        )
        db.execute("DELETE FROM exchange_rates")
        db.execute("UPDATE users SET base_currency='RUB'")
    command.downgrade(config, "0046")
    with closing(sqlite3.connect(path)) as db:
        assert _revision(db) == "0046"
        assert not db.execute("PRAGMA table_info(exchange_rates)").fetchall()
        assert "base_currency" not in {r[1] for r in db.execute("PRAGMA table_info(users)")}
