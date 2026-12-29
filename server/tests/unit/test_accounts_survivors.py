# Copyright (c) 2026
"""
Unit tests pinning the account router's own SQL and failure text.

The accounts router is where a user learns why a write was refused: a malformed
colour, an oversized icon, a card tail without digits, a second account with the
same name, a connection that belongs to somebody else. Those strings are shown
verbatim in the client, so every rejection here is asserted as the (status,
detail) pair rather than just a status code. The patch helpers are also driven
against a real SQLite database so each of the nine ``UPDATE accounts``
statements has to execute, with the exact column it names, for the stored row to
end up as asserted.
"""

import sqlite3
from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException

import monori.server.app.db as dbmod
from monori.server.app.routers.accounts import (
    MAX_CARD_TAIL_DIGITS,
    MAX_ICON_IMAGE,
    AccountPatch,
    _clean_tails,
    _ensure_account_name_available,
    _require_account,
    _update_account_connection,
    _update_account_fields,
    _update_account_tails,
    _update_icon_image,
    _validate_color,
    _validate_icon_image,
)

SMALL_IMAGE = "data:image/png;base64,QUJD"
OVER_SIZE_IMAGE = "data:image/png;base64," + "A" * (MAX_ICON_IMAGE + 1)
LONG_TAIL = "1" * (MAX_CARD_TAIL_DIGITS + 1)


def _db(tmp_path: Path) -> sqlite3.Connection:
    connection = dbmod.connect(str(tmp_path / "t.db"))
    connection.execute(
        "INSERT INTO users (email, email_canonical, password_hash, created_at)"
        " VALUES ('u@e.co', 'u@e.co', 'h', 't')",
    )
    connection.execute(
        "INSERT INTO bank_connections (user_id, bank, kind, created_at, updated_at)"
        " VALUES (1, 'tinkoff', 'import', 't', 't')",
    )
    connection.commit()
    return connection


def _uid(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT id FROM users").fetchone()
    assert row is not None
    return int(row[0])


def _account_id(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT id FROM accounts").fetchone()
    assert row is not None
    return int(row["id"])


def _connection_id(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT id FROM bank_connections").fetchone()
    assert row is not None
    return int(row["id"])


def _stored(connection: sqlite3.Connection) -> dict[str, object]:
    row = connection.execute("SELECT * FROM accounts").fetchone()
    assert row is not None
    return dict(row)


def _account(connection: sqlite3.Connection, name: str) -> None:
    connection.execute(
        "INSERT INTO accounts (user_id, name, type, currency, sort)"
        " VALUES (?, ?, 'cash', 'RUB', 1)",
        (_uid(connection), name),
    )
    connection.commit()


@pytest.mark.parametrize("color", ["blue", "#FFF", "ffffff", "#12345", "#1234567"])
def test_color_rejection_names_the_hex_contract(color: str) -> None:
    with pytest.raises(HTTPException) as raised:
        _validate_color(color)
    assert (raised.value.status_code, raised.value.detail) == (
        400,
        "color must be a #rrggbb hex string",
    )


def test_a_well_formed_hex_color_is_accepted() -> None:
    _validate_color("#2f6feb")
    _validate_color("#000000")


@pytest.mark.parametrize("image", [OVER_SIZE_IMAGE, "data:text/plain;base64,AAAA"])
def test_icon_image_rejection_names_both_limits(image: str) -> None:
    with pytest.raises(HTTPException) as raised:
        _validate_icon_image(image)
    assert (raised.value.status_code, raised.value.detail) == (
        400,
        "icon image must be a data URL image under the size limit",
    )


@pytest.mark.parametrize("tail", ["", "*", "no-digits", "  ", LONG_TAIL])
def test_card_tail_rejection_states_the_digit_range(tail: str) -> None:
    with pytest.raises(HTTPException) as raised:
        _clean_tails([tail])
    assert (raised.value.status_code, raised.value.detail) == (
        400,
        f"card tail must be 1-{MAX_CARD_TAIL_DIGITS} digits",
    )


def test_card_tails_keep_the_digits_and_drop_the_decoration() -> None:
    assert _clean_tails(["  81 81  ", "*29-47"]) == "8181,2947"
    assert _clean_tails(["*8181", "8181"]) == "8181"
    assert _clean_tails(["00000000"]) == "00000000"
    assert _clean_tails([]) == ""


def test_duplicate_name_rejection_is_scoped_to_the_owner_and_the_account(
    tmp_path: Path,
) -> None:
    connection = _db(tmp_path)
    _account(connection, "Wallet")
    _account(connection, "Vault")
    wallet = _account_id(connection)

    with pytest.raises(HTTPException) as raised:
        _ensure_account_name_available(connection, wallet, _uid(connection), "Vault")
    assert (raised.value.status_code, raised.value.detail) == (
        409,
        "account with this name already exists",
    )

    _ensure_account_name_available(connection, wallet, _uid(connection), "Wallet")
    _ensure_account_name_available(connection, wallet, _uid(connection), "Broker")
    _ensure_account_name_available(connection, wallet, _uid(connection), None)
    _ensure_account_name_available(connection, wallet, _uid(connection) + 1, "Vault")


def test_unknown_account_and_unknown_connection_are_different_answers(
    tmp_path: Path,
) -> None:
    connection = _db(tmp_path)
    _account(connection, "Wallet")
    uid, account_id = _uid(connection), _account_id(connection)

    _require_account(connection, account_id, uid)
    with pytest.raises(HTTPException) as missing:
        _require_account(connection, account_id + 1, uid)
    assert (missing.value.status_code, missing.value.detail) == (404, "account not found")
    with pytest.raises(HTTPException) as foreign:
        _require_account(connection, account_id, uid + 1)
    assert (foreign.value.status_code, foreign.value.detail) == (404, "account not found")

    with pytest.raises(HTTPException) as unknown:
        _update_account_connection(connection, account_id, uid, _connection_id(connection) + 1)
    assert (unknown.value.status_code, unknown.value.detail) == (400, "unknown connection")
    with pytest.raises(HTTPException) as foreign_link:
        _update_account_connection(connection, account_id, uid + 1, _connection_id(connection))
    assert (foreign_link.value.status_code, foreign_link.value.detail) == (
        400,
        "unknown connection",
    )


def test_linking_a_connection_detaches_only_on_an_explicit_zero(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    _account(connection, "Wallet")
    uid, account_id, connection_id = (
        _uid(connection),
        _account_id(connection),
        _connection_id(connection),
    )

    _update_account_connection(connection, account_id, uid, connection_id)
    connection.commit()
    assert _stored(connection)["connection_id"] == connection_id

    _update_account_connection(connection, account_id, uid, None)
    connection.commit()
    assert _stored(connection)["connection_id"] == connection_id

    _update_account_connection(connection, account_id, uid, 0)
    connection.commit()
    assert _stored(connection)["connection_id"] is None


def test_every_mutable_patch_field_reaches_its_own_column(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    _account(connection, "Old")
    account_id = _account_id(connection)
    written: set[str] = set()

    def record_update(
        action: int,
        table: str | None,
        column: str | None,
        _database: str | None,
        _trigger: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_UPDATE and table == "accounts" and column is not None:
            written.add(column)
        return sqlite3.SQLITE_OK

    connection.set_authorizer(record_update)
    _update_account_fields(
        connection,
        account_id,
        _uid(connection),
        AccountPatch(
            name="Wallet",
            type="card",
            off_budget=True,
            icon="ruble",
            color="#ff00aa",
            currency="EUR",
            opening_balance=-2500,
            opening_date="2026-01-31",
            archived=True,
            bank_ref="  ref-9  ",
            icon_image=SMALL_IMAGE,
        ),
    )
    connection.commit()

    assert written == {
        "name",
        "type",
        "off_budget",
        "icon",
        "color",
        "opening_balance",
        "opening_date",
        "archived",
        "bank_ref",
        "icon_image",
    }
    row = _stored(connection)
    assert row["name"] == "Wallet"
    assert row["type"] == "card"
    assert row["off_budget"] == 1
    assert row["icon"] == "ruble"
    assert row["color"] == "#ff00aa"
    assert row["currency"] == "RUB"
    assert row["opening_balance"] == -2500
    assert row["opening_date"] == "2026-01-31"
    assert row["archived"] == 1
    assert row["bank_ref"] == "ref-9"
    assert row["icon_image"] == SMALL_IMAGE


def test_absent_patch_fields_leave_the_stored_row_untouched(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    _account(connection, "Wallet")
    account_id = _account_id(connection)
    before = _stored(connection)

    _update_account_fields(connection, account_id, _uid(connection), AccountPatch())
    connection.commit()

    after = _stored(connection)
    assert {key: after[key] for key in before if key != "id"} == {
        key: before[key] for key in before if key != "id"
    }


def test_icon_image_and_card_tails_have_their_own_update_path(tmp_path: Path) -> None:
    connection = _db(tmp_path)
    _account(connection, "Wallet")
    account_id = _account_id(connection)

    _update_icon_image(connection, account_id, SMALL_IMAGE)
    _update_account_tails(connection, account_id, ["*8181", " 8181 ", "29-47"])
    connection.commit()
    assert _stored(connection)["icon_image"] == SMALL_IMAGE
    assert _stored(connection)["card_tails"] == "8181,2947"

    _update_icon_image(connection, account_id, "")
    _update_account_tails(connection, account_id, [])
    connection.commit()
    assert _stored(connection)["icon_image"] is None
    assert _stored(connection)["card_tails"] == ""

    _update_icon_image(connection, account_id, None)
    _update_account_tails(connection, account_id, None)
    connection.commit()
    assert _stored(connection)["icon_image"] is None
    assert _stored(connection)["card_tails"] == ""
