# Copyright (c) 2026
"""
In-app authentication: register, obtain a token, and read the current user.

This is the skeleton of issue #34 — real accounts that sign in to monori itself.
Per-user data ownership (scoping every table to a user) is a later phase; for now
these endpoints stand up registration and OAuth2 password-grant login, and expose
a ``current_user`` dependency other routes can adopt.
"""

import sqlite3
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import ConfigDict, Field, model_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass
from pydantic_core import ArgsKwargs

from monori.common import JsonValue
from monori.server.app.admin import admin_emails
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.currencies import validate as validate_currency
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import UserRecord, db_int, row_int, row_str
from monori.server.app.deps import UserResponse, conn, serialize_user
from monori.server.app.emails import canonical_email, normalize_email
from monori.server.app.money import (
    base_currency,
    reprice_plans,
    reprice_user,
    validate_account_valuations,
)
from monori.server.app.rates import today_iso
from monori.server.app.security import (
    create_access_token,
    hash_password,
    sso_only_users,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

MIN_PASSWORD_LEN = 8
MAX_EMAIL_LEN = 254
INVALID_EMAIL_DETAIL = "invalid email"
DUPLICATE_EMAIL_DETAIL = "email already registered"
CREATED_AT_FORMAT = "%Y-%m-%dT%H:%M:%S"


class _PreferenceBodyError(ValueError):
    """
    Indicate that preference input is not a JSON object.
    """


MIN_LENGTH_DETAIL = "password must be at least {minimum} characters"
INSERT_USER_SQL = (
    "INSERT INTO users (email, email_canonical, password_hash, created_at) VALUES (?, ?, ?, ?)"
)
USER_COUNT_SQL = "SELECT COUNT(*) FROM users"
ASSIGN_ACCOUNTS_SQL = "UPDATE accounts SET user_id=? WHERE user_id IS NULL"
ASSIGN_GROUPS_SQL = "UPDATE category_groups SET user_id=? WHERE user_id IS NULL"
ASSIGN_CONNECTIONS_SQL = "UPDATE bank_connections SET user_id=? WHERE user_id IS NULL"
USER_ACCOUNT_SQL = "SELECT id FROM accounts WHERE user_id=?"
INSERT_CASH_ACCOUNT_SQL = (
    "INSERT INTO accounts (user_id, name, type, currency, sort)"
    " VALUES (?, 'Cash', 'cash', 'RUB', 1)"
)
SELECT_USER_SQL = (
    "SELECT id, email, created_at, is_admin, last_login, base_currency, default_account_id"
    " FROM users WHERE id=?"
)


def _valid_email(email: str) -> bool:
    """
    Shape check for an email: one ``@``, non-empty local part, and a dotted.

    domain with no empty labels. Linear and non-backtracking (bounded by.
    ``MAX_EMAIL_LEN``) so it cannot be driven into a ReDoS.
    """
    if not email or len(email) > MAX_EMAIL_LEN or any(ch.isspace() for ch in email):
        return False
    local, sep, domain = email.partition("@")
    if not sep or not local or "@" in domain or "." not in domain:
        return False
    return all(domain.split("."))


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class RegisterBody:
    """Represent RegisterBody."""

    email: str
    password: str


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class TokenResponse:
    """Represent TokenResponse."""

    access_token: str
    token_type: "OAuthTokenType"


class OAuthTokenType(StrEnum):
    """Represent OAuthTokenType."""

    BEARER = "bearer"


def create_user(
    c: DatabaseConnection, raw_email: str, password: str, *, commit: bool = True
) -> UserResponse:
    """
    Validate and insert a user (with a default Cash account), returning the.

    serialized user. Shared by public registration and admin user creation.
    Raises HTTPException on invalid input or duplicate email.

    Duplicates are rejected on the canonical form of the address, so a single
    real mailbox cannot register several accounts through provider aliasing
    (Gmail dots, ``+tag`` sub-addressing).
    """
    if sso_only_users() is not None:
        raise HTTPException(403, "Account creation is disabled")
    email = normalize_email(raw_email)
    if not _valid_email(email):
        raise HTTPException(400, INVALID_EMAIL_DETAIL)
    if len(password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, MIN_LENGTH_DETAIL.format(minimum=MIN_PASSWORD_LEN))
    now = datetime.now(UTC).strftime(CREATED_AT_FORMAT)
    password_hash = hash_password(password)
    try:
        begin_write(c)
        cur = c.execute(INSERT_USER_SQL, (email, canonical_email(email), password_hash, now))
    except sqlite3.IntegrityError:
        c.rollback()
        raise HTTPException(409, DUPLICATE_EMAIL_DETAIL) from None
    uid = db_int(cur.lastrowid, "lastrowid")
    count_row = c.execute(USER_COUNT_SQL).fetchone()
    if count_row is not None and db_int(count_row[0], "count") == 1:
        c.execute(ASSIGN_ACCOUNTS_SQL, (uid,))
        c.execute(ASSIGN_GROUPS_SQL, (uid,))
        c.execute(ASSIGN_CONNECTIONS_SQL, (uid,))
    if not c.execute(USER_ACCOUNT_SQL, (uid,)).fetchone():
        c.execute(INSERT_CASH_ACCOUNT_SQL, (uid,))
    row = c.execute(SELECT_USER_SQL, (uid,)).fetchone()
    if row is None:
        msg = "created user was not found"
        raise RuntimeError(msg)
    if commit:
        c.commit()
    return serialize_user(UserRecord.from_row(row))


@router.post("/register")
def register(body: RegisterBody) -> UserResponse:
    """Handle register."""
    c = conn()
    try:
        return create_user(c, body.email, body.password)
    finally:
        c.close()


def record_login(c: DatabaseConnection, user_id: int, email: str) -> None:
    """Refresh privileges and audit a successful login in the current transaction."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    admin_canon = {canonical_email(e) for e in admin_emails()}
    c.execute(
        "UPDATE users SET is_admin=?, last_login=? WHERE id=?",
        (1 if canonical_email(email) in admin_canon else 0, now, user_id),
    )
    c.execute(
        "INSERT INTO activity_events (user_id, kind, created_at) VALUES (?, 'login', ?)",
        (user_id, now),
    )


@router.post("/token")
def token(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> TokenResponse:
    """OAuth2 password grant: ``username`` is the email. Returns a bearer token."""
    if sso_only_users() is not None:
        raise HTTPException(403, "Password sign-in is disabled")
    email = normalize_email(form.username)
    c = conn()
    try:
        row = c.execute(
            "SELECT id, password_hash FROM users WHERE email_canonical=?",
            (canonical_email(email),),
        ).fetchone()

        if row is None:
            raise HTTPException(401, "no account is registered for this email")
        password_hash = row_str(row, "password_hash")
        user_id = row_int(row, "id")
        if not verify_password(password_hash, form.password):
            raise HTTPException(401, "incorrect password")

        record_login(c, user_id, email)
        c.commit()
    finally:
        c.close()
    return TokenResponse(
        access_token=create_access_token(user_id),
        token_type=OAuthTokenType.BEARER,
    )


@router.get("/me")
def me(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> UserResponse:
    """Handle me."""
    return user.to_api_dict()


@pydantic_dataclass(config=ConfigDict(extra="forbid", populate_by_name=True))
class MePatch:
    """Represent MePatch."""

    default_account_id: int | None = Field(default=None, alias="defaultAccountId")
    base_currency: str | None = Field(default=None, alias="baseCurrency")
    default_account_id_provided: bool = Field(default=False, exclude=True, repr=False)

    @model_validator(mode="before")
    @classmethod
    def record_presence(cls, values: JsonValue | ArgsKwargs) -> JsonValue | ArgsKwargs:
        """
        Record whether the caller explicitly supplied the nullable preference.
        """
        positional_default = False
        if isinstance(values, ArgsKwargs):
            data = values.kwargs
            if data is None:
                data = {}
            positional_default = bool(values.args)
        elif isinstance(values, dict):
            data = values
        else:
            raise _PreferenceBodyError
        data["default_account_id_provided"] = (
            positional_default or "defaultAccountId" in data or "default_account_id" in data
        )
        if isinstance(values, ArgsKwargs):
            return ArgsKwargs(values.args, data)
        return values


@router.patch("/me")
def patch_me(
    body: MePatch,
    user: Annotated[AuthenticatedUser, Depends(current_user)],
) -> UserResponse:
    """
    User-level preferences. ``defaultAccountId`` is where imports land rows no.

    card number can route; null clears it and those rows go back to being.
    assigned by hand.
    """
    uid = user.id
    c = conn()
    try:
        begin_write(c)
        if body.base_currency is not None:
            old_currency = base_currency(c, uid)
            new_currency = validate_currency(body.base_currency)
            if new_currency != old_currency:
                c.execute(
                    "UPDATE users SET base_currency=?, ledger_revision=ledger_revision+1"
                    " WHERE id=?",
                    (new_currency, uid),
                )
                reprice_user(c, uid)
                reprice_plans(c, uid, old_currency, new_currency, today_iso())
                validate_account_valuations(
                    c,
                    (
                        row_int(row, "id")
                        for row in c.execute("SELECT id FROM accounts WHERE user_id=?", (uid,))
                    ),
                )
        default_account_id = body.default_account_id
        if (
            default_account_id is not None
            and not c.execute(
                "SELECT id FROM accounts WHERE id=? AND user_id=?",
                (default_account_id, uid),
            ).fetchone()
        ):
            raise HTTPException(400, "unknown account")
        if body.default_account_id_provided:
            c.execute("UPDATE users SET default_account_id=? WHERE id=?", (default_account_id, uid))
        c.commit()
        row = c.execute(
            "SELECT id, email, created_at, is_admin, last_login, base_currency, default_account_id"
            " FROM users WHERE id=?",
            (uid,),
        ).fetchone()
        if row is None:
            msg = "updated user was not found"
            raise RuntimeError(msg)
        return serialize_user(UserRecord.from_row(row))
    finally:
        c.close()
