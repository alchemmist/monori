# Copyright (c) 2026
"""#820: exercise authenticated projection separately from strict dangling input rejection."""

import json
from contextlib import closing

import monori_mfk
import pytest

from monori.server.app.pg_runtime import Connection
from monori.server.fixtures.historical import VISIBILITY, set_visibility
from monori.server.fixtures.postgres import RefusedError, seed
from monori.server.fixtures.story import generate
from monori.server.fixtures.tests.postgres import check_budget, sign_in


@pytest.mark.parametrize("case", VISIBILITY)
def test_hidden_legs(pg_target: str, password: str, case: str) -> None:
    story = generate()
    copy = seed(story, password)
    with closing(Connection(pg_target)) as db, db:
        set_visibility(db, copy, case)
    debit, credit = (copy.ids[key] for key in ("cash.out.2026-06", "cash.in.2026-06"))
    hidden = {i for i, flag in zip((debit, credit), VISIBILITY[case], strict=True) if flag}
    expected = {copy.ids[e.key] for e in story.entries if not e.hidden} - hidden
    client = sign_in("demo", password)
    with closing(Connection(pg_target)) as db:
        revision = db.execute(
            "SELECT ledger_revision FROM users WHERE id=?", (copy.user_id,)
        ).fetchone()
        for _ in range(2):
            snapshot = client.get("/api/snapshot").json()
            assert {t["id"] for t in snapshot["transactions"]} == expected
            managed = client.get("/api/transfers").json()["rows"]
            assert len(managed) == 72
            assert (debit, credit) in {(t["out_tx_id"], t["in_tx_id"]) for t in managed}
            assert snapshot["transfers"] == [
                t for t in managed if not hidden or t["out_tx_id"] != debit
            ]
            check_budget(client, copy.ids)
            if hidden:
                corrupt = {**snapshot, "transfers": managed}
                with pytest.raises(ValueError, match="missing_leg"):
                    monori_mfk.budget_basis(json.dumps(corrupt).encode(), "2023-01")
        assert (
            db.execute("SELECT ledger_revision FROM users WHERE id=?", (copy.user_id,)).fetchone()
            == revision
        )


def test_legacy_state_refuses_remote_mode(
    pg_target: str, password: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = seed(generate(), password)
    monkeypatch.setenv("MONORI_FIXTURE_TARGET", "kosm-pr")
    with closing(Connection(pg_target)) as db:
        with pytest.raises(RefusedError, match="private-pgtests"):
            set_visibility(db, copy, "both-hidden")
        assert db.execute("SELECT count(*) FROM transactions WHERE hidden<>0").fetchone() == (1,)
