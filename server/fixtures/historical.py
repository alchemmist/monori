# Copyright (c) 2026
"""Historical transfer visibility states for isolated local browser and PostgreSQL probes."""

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.postgres import Copy, RefusedError, _check_cluster, _cluster

VISIBILITY = {
    "visible": (False, False),
    "debit-hidden": (True, False),
    "credit-hidden": (False, True),
    "both-hidden": (True, True),
}


def set_visibility(db: Connection, copy: Copy, case: str) -> None:
    """Only a socket-only private test database may contain forbidden legacy rows."""
    _check_cluster(db, _cluster())
    debit, credit = VISIBILITY[case]
    for key, hidden in (("cash.out.2026-06", debit), ("cash.in.2026-06", credit)):
        if hidden:
            changed = db.execute(
                "UPDATE transactions SET hidden=1 WHERE id=? AND account_id IN "
                "(SELECT id FROM accounts WHERE user_id=?)",
                (copy.ids[key], copy.user_id),
            )
            if changed.rowcount != 1:
                msg = f"{key}: expected one owned transfer leg"
                raise RefusedError(msg)
