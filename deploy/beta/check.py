# Copyright (c) 2026
"""Exercise the normal auth and snapshot routes inside the isolated CI image."""

import http.client
import json
import os
from urllib.parse import urlencode

from monori.server.fixtures.preview import binding
from monori.server.fixtures.story import generate


def check() -> None:
    """Fail closed without logging bearer tokens, connection strings or response bodies."""
    if os.environ.get("MONORI_FIXTURE_TARGET") != "internal-smoke":
        msg = "Only the isolated image smoke test may run this check"
        raise SystemExit(msg)
    _, _, password = binding()
    api = http.client.HTTPConnection("127.0.0.1", 8000, timeout=10)
    try:
        api.request(
            "POST",
            "/api/auth/token",
            urlencode({"username": "reviewer@example.invalid", "password": password}),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        token = json.load(api.getresponse())["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        api.request("GET", "/api/auth/me", headers=headers)
        user = json.load(api.getresponse())
        if user["isAdmin"] or user["email"] != "reviewer@example.invalid":
            msg = "Incorrect preview user"
            raise SystemExit(msg)
        api.request("GET", "/api/snapshot", headers=headers)
        data = json.load(api.getresponse())
        story = generate()
        if (
            len(data["transactions"]) != sum(not e.hidden for e in story.entries)
            or len(data["transfers"]) != sum(bool(e.incoming_from) for e in story.entries)
            or not data["budgets"]
            or data["connections"]
        ):
            msg = "Incomplete preview ledger"
            raise SystemExit(msg)
    finally:
        api.close()


if __name__ == "__main__":
    check()
