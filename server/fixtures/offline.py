# Copyright (c) 2026
"""Create offline browser cases only inside an empty throwaway SQLite database."""

import json
import os
import secrets
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from monori.server.app.db import connect
from monori.server.app.db_records import db_int
from monori.server.app.routers.auth_router import create_user
from monori.server.fixtures.focused import Ledger
from monori.server.fixtures.postgres import RefusedError, _identity
from monori.server.fixtures.story import generate


def _visual(cash: Ledger) -> None:
    book = replace(cash, account=cash.card("Travel Card"))
    daily = book.group("Daily expenses")
    income = book.group("Earnings", "income")
    for name, description, amount in (
        ("Salary", "Payroll", 15000000),
        ("Groceries", "Market", -325000),
        ("Rent", "Apartment", -6000000),
        ("Coffee", "Coffee cart", -35000),
        ("Transport", "Train", -120000),
    ):
        category = book.category(income if amount > 0 else daily, name)
        book.plan(category, abs(amount))
        for month in ("04", "05", "06"):
            book.purchase(description, amount, category, day=f"2026-{month}-10")
    book.purchase("Mixed receipt", -85000, day="2026-06-12")


def prepare_offline(path: Path, *, visual: bool) -> list[str]:
    """Never accept a DSN or an existing user; return ephemeral orchestration records."""
    if os.environ.get("MONORI_DATABASE_URL") or path.is_symlink():
        msg = "Only an empty offline database may be prepared"
        raise RefusedError(msg)
    case = "visual" if visual else "sync"
    origin = "http://localhost:8000" if visual else "http://127.0.0.1:18079"
    fingerprint = generate().fingerprint()
    records = []
    with closing(connect(path)) as db, db:
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            msg = "Refusing to populate an existing ledger"
            raise RefusedError(msg)
        for _ in range(8 if visual else 4):
            password = secrets.token_urlsafe(32)
            email = _identity("browser-" + secrets.token_hex(12), password)
            user = create_user(db, email, password, commit=False)
            row = db.execute("SELECT id FROM accounts WHERE user_id=?", (user.id,)).fetchone()
            if row is None:
                msg = "No registered cash account"
                raise RefusedError(msg)
            book = Ledger(db, user.id, db_int(row[0]))
            if visual:
                _visual(book)
            else:
                book.card("LongAccountName" * 4)
            records.append(
                json.dumps(
                    {
                        "case": case,
                        "origin": origin,
                        "email": email,
                        "password": password,
                        "fingerprint": fingerprint,
                        "ids": {},
                    }
                )
            )
    return records


def main() -> None:
    """Stream only into the private file descriptor of the isolated visual launcher."""
    if os.environ.get("MONORI_FIXTURE_TARGET") != "visual-compose" or sys.stdout.isatty():
        msg = "Use the isolated visual launcher"
        raise RefusedError(msg)
    records = prepare_offline(Path("/app/data/monori.db"), visual=True)
    sys.stdout.write("".join(f"{record}\n" for record in records))


if __name__ == "__main__":
    main()
