# Copyright (c) 2026
"""Compare reviewed coverage with a private migrated PostgreSQL household."""

from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field

from psycopg import sql

from monori.server.app.db_records import db_str
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    ConnectionStatus,
    GoalStatus,
    TransactionSource,
)
from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.keys import KEYS
from monori.server.fixtures.policy import CHECKS, EXCEPTIONS, TABLES, Policy
from monori.server.fixtures.scenarios import inspect_handles

_SCOPES = {
    "owned": "t.user_id = %s",
    "identity": "t.id = %s",
    "account": "t.account_id IN (SELECT id FROM accounts WHERE user_id = %s)",
    "group": "t.group_id IN (SELECT id FROM category_groups WHERE user_id = %s)",
    "category": (
        "t.category_id IN (SELECT c.id FROM categories c JOIN category_groups g ON "
        "c.group_id=g.id WHERE g.user_id = %s)"
    ),
    "split": (
        "t.transaction_id IN (SELECT p.id FROM transactions p JOIN accounts a ON "
        "p.account_id=a.id WHERE a.user_id = %s)"
    ),
    "refund": (
        "t.refund_tx_id IN (SELECT p.id FROM transactions p JOIN accounts a ON "
        "p.account_id=a.id WHERE a.user_id = %s)"
    ),
    "shared": "TRUE",
}
_EXPECTED: dict[str, AbstractSet[str]] = {
    "accounts.type": set(AccountType),
    "accounts.off_budget": {"0", "1"},
    "accounts.archived": {"0", "1"},
    "categories.goal_status": set(GoalStatus),
    "category_group_types.type": set(CategoryGroupKind),
    "transactions.source": {"manual", "import"},
    "transactions.hidden": {"0", "1"},
    "transfers.origin": {"manual"},
    "users.base_currency": {"RUB"},
}
_ENUMS = {
    "accounts.type": (AccountType, "cash card savings other"),
    "category_group_types.type": (CategoryGroupKind, "income expense goal"),
    "categories.goal_status": (GoalStatus, "active achieved archived"),
    "bank_connections.status": (
        ConnectionStatus,
        "disconnected awaiting_sms connected error pending",
    ),
    "transactions.source": (
        TransactionSource,
        "manual import sync transfer adjustment workbook sheets recurring",
    ),
}
DISPOSITIONS = {
    "transactions.source": (
        "Sync, workbook, sheets and adjustments require dedicated import journeys; "
        "transfers are linked manual rows. Recurring payments require an enabled schedule, "
        "which the household does not have."
    ),
    "bank_connections.status": (
        "Connector lifecycle states including pending belong to offline connector tests."
    ),
    "transfers.origin": (
        "Automatic matching is checked separately; household pairs are linked manually."
    ),
}


@dataclass
class Coverage:
    """Only counts and policy metadata are reportable; never return sample row values."""

    resolved: dict[str, int] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)
    fields: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def _columns(db: Connection) -> dict[str, set[str]]:
    rows = db.execute(
        "SELECT c.relname,a.attname,a.attnotnull FROM pg_class c JOIN pg_attribute a "
        "ON a.attrelid=c.oid WHERE c.relnamespace='public'::regnamespace AND c.relkind "
        "IN ('r','p') "
        "AND a.attnum>0 AND NOT a.attisdropped ORDER BY c.relname,a.attnum"
    )
    result: dict[str, set[str]] = {}
    for name in db.execute(
        "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND "
        "relkind IN ('r','p')"
    ):
        result[db_str(name[0])] = set()
    for table, column, required in rows:
        result[db_str(table)].add(db_str(column) + ("" if required else "?"))
    return result


def _constraints(db: Connection, report: Coverage) -> None:
    checks = {
        db_str(name): db_str(body)
        for name, body in db.execute(
            "SELECT c.relname||'.'||k.conname,pg_get_constraintdef(k.oid) FROM pg_constraint k "
            "JOIN pg_class c ON c.oid=k.conrelid WHERE "
            "c.relnamespace='public'::regnamespace AND k.contype IN ('c','p','u','f','x')"
        )
    }
    expected = CHECKS | KEYS
    for key in sorted(checks.keys() | expected.keys()):
        if checks.get(key) != expected.get(key):
            report.errors.append(f"{key}: changed constraint; review policy.py or keys.py")
    for name, value in db.execute(
        "SELECT t.typname,e.enumlabel FROM pg_enum e JOIN pg_type t "
        "ON t.oid=e.enumtypid WHERE t.typnamespace='public'::regnamespace ORDER BY 1,2"
    ):
        report.errors.append(f"{name}.{value}: unclassified PostgreSQL enum value")
    for key, (kind, dispositions) in _ENUMS.items():
        for state in sorted(set(kind) ^ set(dispositions.split())):
            report.errors.append(f"{key}.{state}: review finite state policy")


_MIN_WORDS = 5


def _justified(reason: str) -> bool:
    return len(reason.strip().split()) >= _MIN_WORDS and not reason.lower().startswith(
        ("todo", "fixme")
    )


def _measure(db: Connection, uid: int, name: str, policy: Policy, report: Coverage) -> None:
    columns = [k.rstrip("?") for k in policy.columns.split()]
    query = sql.SQL("SELECT {} FROM public.{} t WHERE {}").format(
        sql.SQL(",").join(sql.Identifier("t", c) for c in columns),
        sql.Identifier(name),
        sql.SQL(_SCOPES[policy.scope]),
    )
    rows = db.raw.execute(query, () if policy.scope == "shared" else (uid,)).fetchall()
    report.rows[name] = len(rows)
    if len(rows) != policy.expected:
        report.errors.append(
            f"{name}: expected {policy.expected} {policy.scope} rows, found {len(rows)}"
        )
    for index, col in enumerate(columns):
        key = f"{name}.{col}"
        values = [r[index] for r in rows if r[index] is not None]
        filled = sum(v not in ("", "[]", 0, [], {}) for v in values)
        report.fields[key] = filled
        if key in EXCEPTIONS:
            if filled or not _justified(EXCEPTIONS[key]):
                report.errors.append(f"{key}: stale or unjustified empty-field exception")
        elif not filled:
            report.errors.append(f"{key}: missing meaningful value in prepared household")
        if key in _EXPECTED:
            observed = {str(value) for value in values}
            if observed != _EXPECTED[key]:
                report.errors.append(f"{key}: expected states {sorted(_EXPECTED[key])}")


def _check_table(db: Connection, name: str, policy: Policy, report: Coverage) -> None:
    if not isinstance(policy.expected, str) or not _justified(policy.expected):
        report.errors.append(f"{name}: justified exception required")
    if policy.scope not in ("empty", "infrastructure", "isolated", "runtime"):
        report.errors.append(f"{name}: unknown coverage policy")
    if (
        policy.scope == "empty"
        and db.raw.execute(
            sql.SQL("SELECT 1 FROM public.{} LIMIT 1").format(sql.Identifier(name))
        ).fetchone()
    ):
        report.errors.append(f"{name}: expected empty on private reference cluster")


def inspect_coverage(db: Connection, uid: int) -> Coverage:
    """Validate the pinned reference copy before login or any user changes."""
    report = Coverage()
    actual = _columns(db)
    _constraints(db, report)
    for name in sorted(actual.keys() ^ TABLES.keys()):
        problem = "unclassified table" if name in actual else "stale table policy"
        report.errors.append(f"{name}: {problem}; edit server/fixtures/policy.py")
    for name, policy in TABLES.items():
        if name not in actual:
            continue
        diff = set(policy.columns.split()) ^ actual[name]
        if diff:
            report.errors.append(
                f"{name}: unclassified, stale or changed nullable columns {sorted(diff)}"
            )
            continue
        if policy.scope in _SCOPES:
            _measure(db, uid, name, policy, report)
        else:
            _check_table(db, name, policy, report)
    for key in sorted(EXCEPTIONS.keys() - report.fields.keys()):
        report.errors.append(f"{key}: stale field exception")
    if not report.errors:
        _financial_checks(db, uid, report)
        report.errors.extend(inspect_handles(db, uid, report.resolved))
    return report


def _financial_checks(db: Connection, uid: int, report: Coverage) -> None:
    """Check persisted minor units independently of the generator and its ID map."""
    transfers = db.execute(
        "SELECT credit.amount, count(*) FROM transfers t "
        "JOIN transactions debit ON debit.id=t.out_tx_id "
        "JOIN transactions credit ON credit.id=t.in_tx_id "
        "JOIN accounts src ON src.id=debit.account_id AND src.user_id=t.user_id "
        "JOIN accounts dst ON dst.id=credit.account_id AND dst.user_id=t.user_id "
        "WHERE t.user_id=? AND src.id<>dst.id AND debit.amount=-credit.amount "
        "AND debit.transfer_id=t.id AND credit.transfer_id=t.id "
        "GROUP BY credit.amount ORDER BY credit.amount",
        (uid,),
    ).fetchall()
    if transfers != [(100000, 36), (3500000, 36)]:
        report.errors.append("transfers: expected 36 balanced ATM and 36 savings pairs")
    refunds = db.execute(
        "SELECT p.amount,count(*),sum(r.amount),p.amount+sum(r.amount) "
        "FROM refund_links l JOIN transactions p ON p.id=l.original_tx_id "
        "JOIN transactions r ON r.id=l.refund_tx_id "
        "JOIN accounts a ON a.id=r.account_id JOIN accounts b ON b.id=p.account_id "
        "WHERE a.user_id=? AND b.user_id=a.user_id AND r.amount>0 "
        "GROUP BY p.id ORDER BY p.amount",
        (uid,),
    ).fetchall()
    if refunds != [(-850000, 2, 150000, -700000), (-120000, 1, 120000, 0)]:
        report.errors.append("refund_links: expected net coat -700000 and fully refunded atlas")
    picnic = db.execute(
        "SELECT p.amount,sum(s.amount),min(s.amount),max(s.amount) "
        "FROM splits s JOIN transactions p ON p.id=s.transaction_id "
        "JOIN accounts a ON a.id=p.account_id JOIN categories c ON c.id=s.category_id "
        "JOIN category_groups g ON g.id=c.group_id "
        "WHERE a.user_id=? AND g.user_id=a.user_id GROUP BY p.id",
        (uid,),
    ).fetchall()
    if picnic != [(-100001, -100001, -60001, -40000)]:
        report.errors.append("splits: picnic must conserve -100001 across books and food")
