# Copyright (c) 2026
"""Personal credentials usable only at the MCP endpoint."""

import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response

from monori.server.app.auth import AuthenticatedUser, current_user, user_by_id
from monori.server.app.db_records import db_int
from monori.server.app.deps import conn

router = APIRouter(prefix="/api/mcp-token")
Owner = Annotated[AuthenticatedUser, Depends(current_user)]


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.post("")
def rotate_token(user: Owner, response: Response) -> dict[str, str]:
    """Replace any previous token and return the new secret once."""
    token = "monori_" + secrets.token_urlsafe(32)
    c = conn()
    try:
        c.execute(
            "INSERT INTO mcp_tokens (user_id, digest) VALUES (?, ?) "
            "ON CONFLICT (user_id) DO UPDATE SET digest = excluded.digest",
            (user.id, _digest(token)),
        )
        c.commit()
    finally:
        c.close()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}


@router.delete("", status_code=204)
def revoke_token(user: Owner) -> None:
    """Disable MCP access for the signed-in user."""
    c = conn()
    try:
        c.execute("DELETE FROM mcp_tokens WHERE user_id = ?", (user.id,))
        c.commit()
    finally:
        c.close()


def authenticate(token: str) -> AuthenticatedUser:
    """Check the digest on every request, including discovery."""
    c = conn()
    try:
        row = c.execute(
            "SELECT user_id FROM mcp_tokens WHERE digest = ?", (_digest(token),)
        ).fetchone()
    finally:
        c.close()
    if row is None:
        raise HTTPException(401, "Invalid MCP token", headers={"WWW-Authenticate": "Bearer"})
    return user_by_id(db_int(row["user_id"], "user_id"))
