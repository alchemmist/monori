# Copyright (c) 2026
"""Exercise both directions of the ledger API in the isolated compatibility harness."""

import os
import sys
import time
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def wait_for(db, sql, expected):
    until = time.monotonic() + 120
    while time.monotonic() < until:
        if db.execute(sql).fetchall() == expected:
            return
        time.sleep(0.5)
    raise SystemExit("Timed out waiting for the other ledger version")


def overlap(client, dsn, phase):
    with psycopg.connect(dsn, autocommit=True) as db:
        require(
            db.execute(
                "SELECT current_user, has_table_privilege('alembic_version','UPDATE')"
            ).fetchone()
            == ("monori_app", False),
            "Unexpected runtime role",
        )
        query = (
            "SELECT description, base_amount, actual_account_amount FROM transactions ORDER BY id"
        )
        rows = [("seed", None, None), ("candidate", 0, -20123)]
        if phase == "seed":
            pid = db.info.backend_pid
            print("predecessor ready", flush=True)
            wait_for(
                db, "SELECT description FROM transactions ORDER BY id", [("seed",), ("candidate",)]
            )
            wait_for(db, query, rows)
            require(pid == db.info.backend_pid, "Predecessor connection replaced")
            snapshot = client.get("/api/snapshot").raise_for_status().json()
            [item] = [row for row in snapshot["transactions"] if row["description"] == "candidate"]
            require(item["amount"] == -20000, "Old process lost the candidate amount")
            client.patch(
                f"/api/transactions/{item['id']}", json={"comment": "old edit"}
            ).raise_for_status()
        elif phase == "candidate":
            [seed] = db.execute("SELECT id FROM transactions WHERE description='seed'").fetchall()
            client.patch(
                f"/api/transactions/{seed[0]}", json={"comment": "new edit"}
            ).raise_for_status()
            with db.transaction(force_rollback=True):
                db.execute("UPDATE transactions SET amount=1 WHERE description='seed'")
            require(
                db.execute("SELECT amount FROM transactions WHERE description='seed'").fetchone()
                == (120000,),
                "Rollback changed history",
            )
            db.execute(
                "UPDATE transactions SET base_amount=0, actual_account_amount=-20123 WHERE description='candidate'"
            )
            wait_for(
                db, "SELECT comment FROM transactions ORDER BY id", [("new edit",), ("old edit",)]
            )
        else:
            rows.append(("predecessor", None, None))
        require(
            db.execute(query).fetchall() == rows, "Cross-version edit changed conversion amounts"
        )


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
        if phase == "confirm":
            other = dict(credentials, email="other@example.com")
            post("auth/register", other)
            token = (
                client.post(
                    "/api/auth/token",
                    data={"username": other["email"], "password": other["password"]},
                )
                .raise_for_status()
                .json()
            )
            client.headers.update({"authorization": "Bearer " + token["access_token"]})
            foreign = client.get("/api/snapshot").raise_for_status().json()
            require(not foreign["transactions"], "Another user can see the synthetic ledger")
            client.headers.pop("authorization")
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
        overlap(client, expected, phase)
        print(phase, "verified", len(entries), "prior transactions")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
