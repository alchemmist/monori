# Copyright (c) 2026
"""Server-selected APNs destination and provider authentication."""

import logging
import os
import re
from dataclasses import dataclass, field
from enum import StrEnum
from http import HTTPStatus
from pathlib import Path
from time import time

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, EllipticCurvePrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

log = logging.getLogger(__name__)
HOSTS = {"sandbox": "api.sandbox.push.apple.com", "production": "api.push.apple.com"}
ALERTS = {
    "announcement": "New announcement in Monori.",
    "recurring_reminder": "You have a reminder in Monori.",
}


class Result(StrEnum):
    """Only a device-specific rejection revokes an installation."""

    SENT = "sent"
    REVOKED = "revoked"
    RETRY = "retry"
    REJECTED = "rejected"


@dataclass
class Provider:
    """One sender per API worker, with an in-memory short-lived provider token."""

    environment: str
    topic: str
    team: str
    key_id: str
    key: EllipticCurvePrivateKey = field(repr=False)
    bearer: str = field(default="", repr=False)
    refresh: int = 0

    def _authorization(self) -> str:
        now = int(time())
        if now >= self.refresh:
            self.bearer = jwt.encode(
                {"iss": self.team, "iat": now},
                self.key,
                algorithm="ES256",
                headers={"kid": self.key_id},
            )
            self.refresh = now + 2400
        return f"bearer {self.bearer}"

    def send(self, transport: httpx.BaseTransport, token: str, event: str) -> Result:
        """Call the transport directly: HTTPX's client logs the token-bearing URL at INFO."""
        request = httpx.Request(
            "POST",
            f"https://{HOSTS[self.environment]}/3/device/{token}",
            headers={
                "authorization": self._authorization(),
                "apns-topic": self.topic,
                "apns-push-type": "alert",
                "apns-priority": "10",
                "apns-expiration": "0",
                "apns-collapse-id": event,
            },
            json={"aps": {"alert": ALERTS[event], "sound": "default"}, "event": event},
            extensions={"timeout": httpx.Timeout(5).as_dict()},
        )
        try:
            response = transport.handle_request(request)
            try:
                response.read()
            finally:
                response.close()
        except httpx.TransportError:
            return Result.RETRY
        if response.status_code == HTTPStatus.OK:
            return Result.SENT
        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS or response.is_server_error:
            return Result.RETRY
        if response.status_code == HTTPStatus.GONE:
            return Result.REVOKED
        if response.status_code == HTTPStatus.BAD_REQUEST:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if isinstance(payload, dict) and payload.get("reason") in (
                "BadDeviceToken",
                "DeviceTokenNotForTopic",
            ):
                return Result.REVOKED
        return Result.REJECTED


def configure() -> Provider | None:
    """Read only explicit server settings at startup; never infer production."""
    if os.getenv("MONORI_APNS_ENABLED") != "1":
        return None
    try:
        environment = os.environ["MONORI_APNS_ENVIRONMENT"]
        topic = os.environ["MONORI_APNS_TOPIC"]
        team = os.environ["MONORI_APNS_TEAM_ID"]
        key_id = os.environ["MONORI_APNS_KEY_ID"]
        key = load_pem_private_key(Path(os.environ["MONORI_APNS_KEY_FILE"]).read_bytes(), None)
    except (KeyError, OSError, TypeError, ValueError, UnsupportedAlgorithm):
        log.warning("APNs disabled: incomplete configuration or unreadable key")
        return None
    if (
        environment not in HOSTS
        or not re.fullmatch(r"[A-Za-z0-9.-]{1,255}", topic)
        or not all(re.fullmatch(r"[A-Z0-9]{10}", value) for value in (team, key_id))
        or not isinstance(key, EllipticCurvePrivateKey)
        or not isinstance(key.curve, SECP256R1)
    ):
        log.error("APNs disabled: invalid configuration")
        return None
    return Provider(environment, topic, team, key_id, key)
