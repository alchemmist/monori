# Copyright (c) 2026
"""Connection records and state shared by sync handlers."""

from dataclasses import dataclass

from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from monori.common import JsonObject
from monori.server.app import crypto
from monori.server.app import db as dbmod
from monori.server.app.domain_types import ConnectionStatus


@dataclass(slots=True)
class ConnectionRow:
    """Represent ConnectionRow."""

    id: int
    bank: str
    kind: str
    credentials_encrypted: bytes | memoryview | None
    session_encrypted: bytes | memoryview | None
    last_sync: str | None
    pending_account_id: int | None
    status: ConnectionStatus
    last_error: str | None
    created_at: str
    updated_at: str


@dataclass(slots=True)
class LinkedAccount:
    """Represent LinkedAccount."""

    id: int
    name: str
    bank_ref: str | None


@dataclass(slots=True)
class SyncContext:
    """Represent shared state for a connection sync."""

    connection: dbmod.DatabaseConnection
    row: ConnectionRow
    credentials: JsonObject
    session: JsonObject | None
    user_id: int
    scheduled: bool = False


def decrypt_connection(blob: bytes | memoryview | None) -> JsonObject | None:
    """Keep unreadable saved secrets intact until the owner replaces them."""
    try:
        return crypto.decrypt(blob)
    except InvalidToken:
        raise HTTPException(
            409, "Saved connection data cannot be decrypted. Re-enter your credentials and retry."
        ) from None
