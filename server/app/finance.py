# Copyright (c) 2026
"""Read an authorized ledger and ask the native kernel for accepted balances."""

import json
from dataclasses import dataclass

import monori_mfk
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from monori.server.app.db_records import row_int, row_optional_int, row_str
from monori.server.app.db_types import DatabaseConnection
from monori.server.app.money import to_base
from monori.server.app.value_types import Money


@dataclass(frozen=True)
class Balance:
    """Accepted account balance and optional reconciliation movement in minor units."""

    accepted: Money
    delta: Money | None


def balances(
    c: DatabaseConnection,
    uid: int,
    openings: dict[int, int],
    actual: dict[int, int] | None = None,
) -> dict[int, Balance]:
    """Use the caller's transaction for both persisted movements and opening amounts."""
    rows = c.execute(
        "SELECT t.account_id, t.amount, t.category_id, t.source, t.transfer_id, t.hidden,"
        " t.date, t.currency, a.currency AS account_currency,"
        " EXISTS(SELECT 1 FROM splits s WHERE s.transaction_id=t.id) AS has_parts"
        " FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE a.user_id=? AND t.account_id IN (SELECT value FROM json_each(?))",
        (uid, json.dumps(list(openings))),
    )
    ledger = {
        "accounts": [{"id": key, "openingBalance": amount} for key, amount in openings.items()],
        "transactions": [
            {
                "accountId": row_int(row, "account_id"),
                "amount": row_int(row, "amount"),
                "accountAmount": to_base(
                    c,
                    row_int(row, "amount"),
                    row_str(row, "currency"),
                    row_str(row, "account_currency"),
                    row_str(row, "date"),
                ),
                "categoryId": row_optional_int(row, "category_id"),
                "source": row["source"],
                "transferId": row["transfer_id"],
                "hidden": bool(row["hidden"]),
                "hasParts": bool(row["has_parts"]),
            }
            for row in rows
        ],
    }
    request = {"balances": {"snapshot": ledger, "actual": actual or {}}}
    result = json.loads(monori_mfk.calculate(json.dumps(request)))
    if "error" in result:
        raise HTTPException(422, result["error"]["code"])
    try:
        return TypeAdapter(dict[int, Balance]).validate_python(result["value"])
    except ValidationError as exc:
        raise HTTPException(422, "balance exceeds the application money range") from exc
