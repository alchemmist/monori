# Copyright (c) 2026
"""Compare a fresh artifact against a separate authenticated, migrated ledger."""

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from monori.server.app.deps import SnapshotResponse
from monori.server.fixtures.export import _normalize, build
from monori.server.fixtures.postgres import RefusedError, seed
from monori.server.fixtures.story import generate
from monori.server.fixtures.tests.postgres import sign_in


def test_published_snapshot_matches_authenticated_ledger(password: str) -> None:
    story = generate()
    copy = seed(story, password)
    client = sign_in("demo", password)
    private = client.get("/api/snapshot").json()
    raw = (Path(os.environ["MONORI_TEST_CLUSTER"]) / "demo.json").read_text()
    public = json.loads(raw)
    data = public.pop("snapshot")
    assert public == {
        "version": 3,
        "asOf": story.as_of.isoformat(),
        "fingerprint": story.fingerprint(),
    }
    for forbidden in [
        password,
        "example.invalid",
        "password_hash",
        "access_token",
        "bankUrl",
        "receipt_id",
        "Synthetic Lenta",
        "Card verification",
        "import_hash",
        "fixture_copies",
    ]:
        assert forbidden not in raw
    assert data["connections"] == []
    assert data["transactionsTotal"] == 960
    assert copy.ids["hidden.verification"] not in {t["id"] for t in data["transactions"]}
    # Compare independently of the exporter, including all budget cells and split/refund values.
    links = {}
    for transfer in private["transfers"]:
        old = transfer["id"]
        assert old not in raw
        transfer["id"] = f"demo-{transfer['out_tx_id']}-{transfer['in_tx_id']}"
        links[old] = transfer["id"]
    private["transfers"].sort(key=lambda t: (t["created_at"], t["out_tx_id"]), reverse=True)
    parts = {part["id"]: part["uid"] for t in data["transactions"] for part in t["splits"]}
    assert len(set(parts.values())) == 2
    for tx in private["transactions"]:
        tx.pop("card", None)
        if tx["transferId"]:
            tx["transferId"] = links[tx["transferId"]]
        for part in tx["splits"]:
            assert part["uid"] not in raw
            part["uid"] = parts[part["id"]]
    assert data == private


def test_refuse_saved_ledger(password: str) -> None:
    copy = seed(generate(), password)
    client = sign_in("demo", password)
    transaction = copy.ids["purchase.pending"]
    client.patch(
        f"/api/transactions/{transaction}", json={"comment": "private edit"}
    ).raise_for_status()
    with pytest.raises(RefusedError, match="empty disposable cluster"):
        build()
    ledger = client.get("/api/snapshot").json()
    assert (
        next(t for t in ledger["transactions"] if t["id"] == transaction)["comment"]
        == "private edit"
    )


def test_reject_unsafe_read_model(password: str) -> None:
    seed(generate(), password)
    client = sign_in("demo", password)
    dto = TypeAdapter(SnapshotResponse).validate_json(client.get("/api/snapshot").content)
    account = replace(dto.accounts[0], bank_ref="secret")
    with pytest.raises(RefusedError, match="connected"):
        _normalize(replace(dto, accounts=[account]))
    with pytest.raises(RefusedError, match="Incomplete"):
        _normalize(replace(dto, transactions_total=9999))
    for tx in (
        replace(dto.transactions[0], hidden=True),
        replace(dto.transactions[0], bank_url="private"),
    ):
        with pytest.raises(RefusedError, match="bank-linked"):
            _normalize(replace(dto, transactions=[tx], transactions_total=1))
