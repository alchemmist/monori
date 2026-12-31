# Copyright (c) 2026
"""Authenticated installation registration and revocation, outside the financial API."""

import hashlib
import re
from collections.abc import Callable, Coroutine
from contextlib import closing
from typing import Annotated, Literal, override
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass

from monori.server.app import crypto, push
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import begin_write
from monori.server.app.deps import conn


class DeviceRoute(APIRoute):
    """Never return the original token-bearing JSON in a validation error."""

    @override
    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        handle = super().get_route_handler()

        async def validated(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid APNs registration") from None

        return validated


router = APIRouter(prefix="/api/push/devices", tags=["push"], route_class=DeviceRoute)
Owner = Annotated[AuthenticatedUser, Depends(current_user)]


@dataclass(config=ConfigDict(extra="forbid"), kw_only=True)
class Registration:
    """The app reports the entitlement environment; it cannot select a destination."""

    token: str = Field(repr=False)
    environment: Literal["sandbox", "production"]


@router.put("/{installation_id}")
def register(
    installation_id: UUID, body: Registration, user: Owner, request: Request
) -> dict[str, bool]:
    """Refresh an unchanged installation, or revoke its previous token and pending work."""
    sender = push.provider(request)
    if sender is None:
        raise HTTPException(503, "Push notifications unavailable")
    if body.environment != sender.environment or not re.fullmatch(
        r"(?:[a-f0-9]{2}){16,256}", body.token
    ):
        raise HTTPException(422, "Invalid APNs registration")
    installation = str(installation_id)
    digest = hashlib.sha256(f"{body.environment}:{sender.topic}:{body.token}".encode()).hexdigest()
    encrypted = crypto.encrypt({"token": body.token}).decode()
    with closing(conn()) as c:
        begin_write(c)
        refreshed = c.execute(
            "UPDATE push_devices SET encrypted=? WHERE user_id=? AND installation=? AND digest=?",
            (encrypted, user.id, installation, digest),
        ).rowcount
        if not refreshed:
            c.execute(
                "DELETE FROM push_devices WHERE user_id=? AND (installation=? OR digest=?)",
                (user.id, installation, digest),
            )
            if c.execute(
                "SELECT 1 FROM push_devices WHERE user_id=? LIMIT 1 OFFSET 9", (user.id,)
            ).fetchone():
                raise HTTPException(409, "Too many devices")
            added = c.execute(
                "INSERT INTO push_devices(registration,user_id,installation,environment,"
                "topic,digest,encrypted)"
                " VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (
                    uuid4().hex,
                    user.id,
                    installation,
                    body.environment,
                    sender.topic,
                    digest,
                    encrypted,
                ),
            ).rowcount
            if not added:
                raise HTTPException(409, "Device unavailable")
        c.commit()
    return {"ok": True}


@router.delete("/{installation_id}")
def unregister(installation_id: UUID, user: Owner) -> dict[str, bool]:
    """Opt out even if delivery is disabled; never disclose another account's devices."""
    with closing(conn()) as c:
        c.execute(
            "DELETE FROM push_devices WHERE user_id=? AND installation=?",
            (user.id, str(installation_id)),
        )
        c.commit()
    return {"ok": True}
