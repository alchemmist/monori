# Copyright (c) 2026
"""Provide backend functionality."""

from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from monori.server.app.db import demo_scope
from monori.server.app.db_records import UserRecord
from monori.server.app.deps import SELECT_USER_SQL, UserResponse, conn, serialize_user
from monori.server.app.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/token", auto_error=True)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser(UserRecord):
    """The signed-in principal, not a valuation readiness decision."""

    def to_api_dict(self) -> UserResponse:
        """Return the same public fields as registration and admin detail."""
        return serialize_user(self)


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
    return AuthenticatedUser.from_row(row)
