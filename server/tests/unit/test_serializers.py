# Copyright (c) 2026
import pathlib
import sqlite3
import sys
from dataclasses import asdict

from monori.server.app.db_records import (
    AccountRecord,
    BudgetRecord,
    CategoryRecord,
    ConnectionRecord,
    GroupRecord,
    TransactionRecord,
)
from monori.server.app.deps import (
    serialize_account,
    serialize_budget,
    serialize_category,
    serialize_connection,
    serialize_group,
    serialize_tx,
)
from monori.server.app.domain_types import (
    AccountType,
    CategoryGroupKind,
    ConnectionStatus,
    TransactionSource,
)


def test_serialize_group() -> None:
    row = GroupRecord(id=1, name="Bills", sort=3, kind=CategoryGroupKind.EXPENSE)
    assert asdict(serialize_group(row)) == {
        "id": 1,
        "name": "Bills",
        "sort": 3,
        "kind": "expense",
    }


def test_serialize_category() -> None:
    row = CategoryRecord(
        id=7,
        group_id=2,
        name="Rent",
        keywords="rent|landlord",
        sort=4,
        archived=True,
    )
    assert asdict(serialize_category(row)) == {
        "id": 7,
        "group_id": 2,
        "name": "Rent",
        "keywords": "rent|landlord",
        "sort": 4,
        "archived": True,
        "goal_target": None,
        "goal_status": None,
        "goal_target_date": None,
    }


def test_serialize_category_archived_false() -> None:
    row = CategoryRecord(id=7, group_id=2, name="Rent", keywords="", sort=4, archived=False)
    assert serialize_category(row).archived is False


def test_serialize_account() -> None:
    row = AccountRecord(
        id=5,
        name="T-Bank",
        type=AccountType.CARD,
        icon="wallet",
        color="#5b6472",
        icon_image=None,
        currency="RUB",
        sort=2,
        archived=False,
        off_budget=True,
        opening_balance=12345,
        opening_date="2024-01-01",
        connection_id=9,
        bank_ref="5858870594",
        card_tails="8181,2947",
    )
    assert asdict(serialize_account(row)) == {
        "id": 5,
        "name": "T-Bank",
        "type": "card",
        "icon": "wallet",
        "color": "#5b6472",
        "icon_image": None,
        "currency": "RUB",
        "sort": 2,
        "archived": False,
        "off_budget": True,
        "opening_balance": 12345,
        "opening_base_amount": 12345,
        "opening_date": "2024-01-01",
        "connection_id": 9,
        "bank_ref": "5858870594",
        "card_tails": ["8181", "2947"],
    }


def test_serialize_account_archived_true() -> None:
    row = AccountRecord(
        id=5,
        name="Old",
        type=AccountType.CASH,
        icon="sack",
        color="#000000",
        icon_image="data:image/png;base64,AAAA",
        currency="USD",
        sort=9,
        archived=True,
        off_budget=False,
        opening_balance=0,
        opening_date=None,
        connection_id=None,
        bank_ref="",
        card_tails="",
    )
    out = serialize_account(row)
    assert out.archived is True
    assert out.icon_image == "data:image/png;base64,AAAA"


def test_serialize_tx() -> None:
    row = TransactionRecord(
        id=11,
        date="2026-01-05T00:00:00",
        amount=-150000,
        base_amount=-150000,
        description="LANDLORD",
        bank_category="Housing",
        currency="USD",
        card="*0012",
        mcc="6513",
        category_id=3,
        account_id=1,
        transfer_id=None,
        comment="note",
        source=TransactionSource.IMPORT,
        hidden=False,
    )
    with sqlite3.connect(":memory:") as connection:
        serialized = asdict(serialize_tx(connection, row, "USD"))
    assert serialized == {
        "id": 11,
        "date": "2026-01-05T00:00:00",
        "amount": -150000,
        "base_amount": -150000,
        "account_amount": -150000,
        "description": "LANDLORD",
        "bank_category": "Housing",
        "currency": "USD",
        "card": "*0012",
        "bank_url": None,
        "mcc": "6513",
        "category_id": 3,
        "account_id": 1,
        "transfer_id": None,
        "comment": "note",
        "source": "import",
        "hidden": False,
        "splits": [],
        "refund_of_id": None,
        "refund_part_id": None,
        "refund_ids": [],
        "refund_amounts": {},
    }


def test_serialize_budget() -> None:
    row = BudgetRecord(category_id=3, year=2026, month=1, amount=150000)
    assert asdict(serialize_budget(row)) == {
        "category_id": 3,
        "year": 2026,
        "month": 1,
        "amount": 150000,
    }


def test_serialize_connection() -> None:
    row = ConnectionRecord(
        id=8,
        bank="tbank",
        kind="playwright",
        status=ConnectionStatus.CONNECTED,
        last_sync="2026-02-01T09:00:00",
        last_error=None,
        has_credentials=True,
        created_at="2026-01-01T00:00:00",
        updated_at="2026-01-02T00:00:00",
    )
    assert asdict(serialize_connection(row)) == {
        "id": 8,
        "bank": "tbank",
        "kind": "playwright",
        "status": "connected",
        "last_sync": "2026-02-01T09:00:00",
        "last_error": None,
        "has_credentials": True,
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-02T00:00:00",
    }


def test_serialize_connection_without_credentials_and_with_error() -> None:
    row = ConnectionRecord(
        id=8,
        bank="tbank",
        kind="playwright",
        status=ConnectionStatus.ERROR,
        last_sync=None,
        last_error="login rejected",
        has_credentials=False,
        created_at="2026-01-01T00:00:00",
        updated_at="2026-01-02T00:00:00",
    )
    out = serialize_connection(row)
    assert out.has_credentials is False
    assert out.last_error == "login rejected"
    assert out.last_sync is None
