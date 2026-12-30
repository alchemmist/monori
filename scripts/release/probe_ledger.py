# Copyright (c) 2026
"""Exercise both directions of the ledger API in the isolated compatibility harness."""

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main(root, phase):
    require(
        root.parent.parent == Path("/tmp") and root.parent.name.startswith("monori-compat."),
        "Not a rehearsal",
    )
    expected = f"postgresql:///monori_compat?host={root.parent}&port=55442"
    require(os.getenv("MONORI_DATABASE_URL") == expected, "Not a disposable database")
    from monori.server.app import main as api

    source = Path(api.__file__).resolve()
    if sys.argv[3:] == ["--image"]:
        require(source == Path("/app/server/app/main.py"), "Unexpected image entrypoint")
    else:
        require(source.is_relative_to(root.resolve()), "Wrong backend version")
    rows = [("seed", 120000), ("candidate", -20000), ("predecessor", -7500)]
    index = ["seed", "candidate", "predecessor", "confirm"].index(phase)
    credentials = {"email": "compat@example.com", "password": "synthetic-only-824"}
    with TestClient(api.app) as client:

        def post(path, body):
            response = client.post("/api/" + path, json=body)
            response.raise_for_status()
            return response.json()

        if phase == "seed":
            post("auth/register", credentials)
        session = (
            client.post(
                "/api/auth/token",
                data={"username": credentials["email"], "password": credentials["password"]},
            )
            .raise_for_status()
            .json()
        )
        client.headers.update({"authorization": "Bearer " + session["access_token"]})
        if phase == "seed":
            post(
                "accounts",
                {"name": "Synthetic", "type": "card", "currency": "RUB", "openingBalance": 0},
            )
        response = client.get("/api/snapshot").raise_for_status()
        snapshot = response.json()
        budget = client.get("/api/budgets/view?floor=2026").raise_for_status()
        require(budget.content.startswith(b"MBV1"), "Invalid budget view")
        require(
            response.headers["x-monori-cursor"] == budget.headers["x-monori-cursor"],
            "Budget and snapshot disagree on ledger revision",
        )
        entries = sorted((row["description"], row["amount"]) for row in snapshot["transactions"])
        require(entries == sorted(rows[:index]), "Cross-version transaction mismatch")
        if index < len(rows):
            post(
                "transactions",
                {
                    "accountId": snapshot["accounts"][0]["id"],
                    "amount": rows[index][1],
                    "description": phase,
                    "date": "2026-06-10T12:00:00",
                },
            )
        print(phase, "verified", len(entries), "prior transactions")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
