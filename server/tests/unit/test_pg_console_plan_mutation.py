# Copyright (c) 2026
"""Black-box tests for the PostgreSQL console SQL validator ``plan``."""

import pytest

from monori.server.app.pg_console import plan

SCRATCH = {"tmp"}


def _reject(statement: str, scratch: set[str] = SCRATCH) -> str:
    try:
        plan(statement, scratch)
    except ValueError as exc:
        return str(exc).splitlines()[0]
    pytest.fail(f"expected rejection, but plan accepted: {statement!r}")


def test_plan_accepts_scoped_read_only_projection() -> None:
    assert plan(
        "SELECT id, amount FROM transactions WHERE amount > 0 ORDER BY amount DESC LIMIT 10",
        SCRATCH,
    ) == (
        False,
        "SELECT id, amount FROM transactions WHERE amount > 0 ORDER BY amount DESC LIMIT 10",
    )


def test_plan_accepts_allowed_aggregate_functions() -> None:
    assert plan("SELECT count(*), sum(amount), max(amount) FROM transactions", SCRATCH) == (
        False,
        "SELECT count(*), sum(amount), max(amount) FROM transactions",
    )


def test_plan_normalizes_scalar_and_cast_expressions() -> None:
    assert plan(
        "SELECT to_char(created, 'YYYY'), CAST('2026-01-01' AS timestamp) FROM transactions",
        SCRATCH,
    ) == (
        False,
        "SELECT to_char(created, 'YYYY'), CAST('2026-01-01' AS timestamp) FROM transactions",
    )


def test_plan_reads_a_scratch_table_in_its_private_schema() -> None:
    assert plan("SELECT * FROM console_scratch.tmp", SCRATCH) == (
        False,
        "SELECT * FROM console_scratch.tmp",
    )
    assert plan("SELECT * FROM tmp", SCRATCH) == (False, "SELECT * FROM tmp")


def test_plan_accepts_pg_catalog_qualified_allowed_type() -> None:
    assert plan("SELECT CAST(1 AS pg_catalog.integer)", SCRATCH) == (
        False,
        "SELECT CAST(1 AS pg_catalog.integer)",
    )
    assert _reject("SELECT CAST(1 AS other.integer)") == "Unsupported console type"


def test_plan_reads_a_public_prefix_table() -> None:
    assert plan("SELECT * FROM public.transactions", SCRATCH) == (
        False,
        "SELECT * FROM public.transactions",
    )


def test_plan_accepts_join_with_alias() -> None:
    assert plan(
        "SELECT a.id FROM transactions a JOIN accounts b ON a.account_id = b.id",
        SCRATCH,
    ) == (
        False,
        "SELECT a.id FROM transactions AS a INNER JOIN accounts AS b ON a.account_id = b.id",
    )


def test_plan_flags_every_write_statement_as_write() -> None:
    assert plan("UPDATE transactions SET category_id = 5 WHERE id = 1", SCRATCH)[0] is True
    assert plan("DELETE FROM transactions WHERE id = 1", SCRATCH)[0] is True
    assert plan("INSERT INTO activity_events (uid, kind) VALUES (1, 'x')", SCRATCH)[0] is True


def test_plan_accepts_a_plain_scratch_create() -> None:
    assert plan("CREATE TABLE console_scratch.tmp (id integer, note text)", SCRATCH) == (
        True,
        "CREATE TABLE console_scratch.tmp (id integer, note text)",
    )
    assert plan("CREATE TABLE tmp (id integer)", SCRATCH) == (
        True,
        "CREATE TABLE console_scratch.tmp (id integer)",
    )


def test_plan_requires_exactly_one_statement() -> None:
    assert _reject("SELECT 1; SELECT 2") == "Expected exactly one statement"
    assert _reject("   ;   ") == "Expected exactly one statement"


def test_plan_rejects_statements_outside_the_allowed_kinds() -> None:
    assert _reject("GRANT SELECT ON transactions TO bob") == "Unsupported console statement"
    assert _reject("VACUUM") == "Unsupported console statement"
    assert _reject("CREATE TABLE public.foo AS SELECT 1") == "Unsupported console statement"


def test_plan_rejects_a_nested_statement_in_a_cte() -> None:
    assert (
        _reject("WITH x AS (DELETE FROM transactions RETURNING id) SELECT * FROM x")
        == "Unsupported SQL operation"
    )
    assert (
        _reject(
            "WITH gone AS (DELETE FROM transactions WHERE amount > 5) SELECT count(*) FROM gone"
        )
        == "Unsupported SQL operation"
    )
    assert (
        _reject("WITH upd AS (UPDATE transactions SET amount = 1 WHERE id = 2) SELECT * FROM upd")
        == "Unsupported SQL operation"
    )
    assert (
        _reject("WITH ins AS (INSERT INTO transactions VALUES (1, 2, 3)) SELECT * FROM ins")
        == "Unsupported SQL operation"
    )


def test_plan_rejects_system_and_qualified_relations() -> None:
    assert _reject("SELECT * FROM pg_class") == "Relation outside console scope"
    assert _reject("SELECT * FROM sql_dump") == "Relation outside console scope"
    assert _reject("SELECT * FROM mydb.public.transactions") == "Relation outside console scope"


def test_plan_rejects_tables_outside_console_scope() -> None:
    assert _reject("SELECT * FROM nope") == "Unknown console table: nope"
    assert _reject("SELECT * FROM information_schema.tables") == "Unknown console table: tables"
    assert _reject("SELECT * FROM public.tmp", SCRATCH) == "Unknown console table: tmp"
    assert _reject("SELECT * FROM information_schema") == "Relation outside console scope"
    assert _reject("WITH x AS (SELECT * FROM transactions) SELECT * FROM public.x") == (
        "Unknown console table: x"
    )


def test_plan_creates_only_in_the_scratch_schema() -> None:
    assert _reject("CREATE TABLE public.foo (id int)") == "Create tables only in console_scratch"
    assert _reject("CREATE TABLE console_scratch.transactions (id int)") == (
        "Create tables only in console_scratch"
    )


def test_plan_rejects_functions_outside_console_scope() -> None:
    assert _reject("SELECT sleep(1)") == "Function outside console scope"
    assert _reject("SELECT pg_catalog.count(*) FROM transactions") == (
        "Function outside console scope"
    )


def test_plan_rejects_unsupported_types() -> None:
    assert _reject("SELECT CAST(1 AS bytea)") == "Unsupported console type"
    assert _reject("SELECT CAST(1 AS integer[])") == "Unsupported console type"


def test_plan_rejects_unsupported_operators() -> None:
    assert _reject("SELECT 1 # 1") == "Unsupported operator"
    assert _reject("SELECT 1 & 1") == "Unsupported operator"


def test_plan_rejects_custom_ordering_operators_but_keeps_plain_sorts() -> None:
    assert _reject("SELECT * FROM transactions ORDER BY id USING &&") == (
        "Unsupported ordering operator"
    )
    assert plan("SELECT * FROM transactions ORDER BY id DESC", SCRATCH)[0] is False


def test_plan_rejects_scratch_tables_with_storage_options() -> None:
    assert _reject("CREATE TABLE console_scratch.foo (id int) TABLESPACE x") == (
        "Only plain scratch tables are supported"
    )
    assert _reject("CREATE TABLE console_scratch.foo (id int) USING heap") == (
        "Only plain scratch tables are supported"
    )
    assert _reject("CREATE TABLE console_scratch.foo (id int) WITH (oids=false)") == (
        "Only plain scratch tables are supported"
    )
    assert _reject("CREATE TABLE console_scratch.foo (id int) INHERITS (console_scratch.bar)") == (
        "Only plain scratch tables are supported"
    )
    assert _reject("CREATE TABLE console_scratch.foo (id int) PARTITION BY RANGE (id)") == (
        "Only plain scratch tables are supported"
    )
    assert _reject("CREATE TABLE console_scratch.foo OF some_type") == (
        "Only plain scratch tables are supported"
    )
    assert _reject(
        "CREATE TABLE console_scratch.foo PARTITION OF console_scratch.par FOR VALUES IN (1)"
    ) == ("Only plain scratch tables are supported")
