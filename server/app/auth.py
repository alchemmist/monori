# Copyright (c) 2026
"""Provide backend functionality."""

from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from monori.server.app.db import demo_scope
from monori.server.app.db_records import (
    UserRecord,
    db_int,
    db_optional_int,
    db_optional_str,
    db_str,
)
from monori.server.app.db_types import DatabaseRow
from monori.server.app.deps import SELECT_USER_SQL, UserResponse, conn, serialize_user
from monori.server.app.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/token", auto_error=True)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser(UserRecord):
    """The signed-in principal, not a valuation readiness decision."""

    def to_api_dict(self) -> UserResponse:
        """Return the same public fields as registration and admin detail."""
        return serialize_user(self)


def _user_from_row(row: DatabaseRow) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=db_int(row["id"], "id"),
        email=db_str(row["email"], "email"),
        created_at=db_str(row["created_at"], "created_at"),
        is_admin=bool(db_int(row["is_admin"], "is_admin")),
        last_login=db_optional_str(row["last_login"], "last_login"),
        default_account_id=db_optional_int(row["default_account_id"], "default_account_id"),
        base_currency=db_optional_str(row["base_currency"], "base_currency"),
    )


def current_user(token: Annotated[str, Depends(oauth2_scheme)]) -> AuthenticatedUser:
    """Resolve the signed-in user from a bearer token, or raise 401."""
    if scope := demo_scope.get():
        if token != scope.token:
            raise HTTPException(401, "Invalid demo session")
        return user_by_id(scope.user_id)
    try:
        payload = decode_access_token(token)
        subject = payload.sub
        user_id = int(subject)
    except (jwt.InvalidTokenError, KeyError, ValueError) as e:
        raise HTTPException(401, "invalid or expired token") from e
    return user_by_id(user_id)


def user_by_id(user_id: int) -> AuthenticatedUser:
    """Load a verified principal from the current user record."""
    c = conn()
    try:
        row = c.execute(SELECT_USER_SQL, (user_id,)).fetchone()
    finally:
        c.close()
    if row is None:
        raise HTTPException(401, "unknown user")
    return _user_from_row(row)
