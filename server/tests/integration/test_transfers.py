# Copyright (c) 2026
import re
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from monori.server.app.db import connect
from monori.server.app.deps import TransactionResponse
from monori.server.app.pg_runtime import Connection
from monori.server.app.transfer_service import LinkError
from monori.server.tests.conftest import Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration


def legs(api: Api, transfer_id: str) -> list[TransactionResponse]:
    return [
        transaction
        for transaction in api.snapshot().transactions
        if transaction.transfer_id == transfer_id
    ]


def pair(
    api: Api,
    out_account: int,
    in_account: int,
    amount: int = 5000,
    dates: tuple[str, str] = ("2026-03-10", "2026-03-10"),
) -> tuple[int, int]:
    """
    Two ordinary transactions that together look like a transfer, as a bank.

    would deliver them: nothing links them yet.
    """
    out_date, in_date = dates
    out_id = api.tx(f"{out_date}T09:00:00", -amount, TransactionOptions(account_id=out_account))
    in_id = api.tx(f"{in_date}T18:00:00", amount, TransactionOptions(account_id=in_account))
    return out_id, in_id


def test_transfer_creates_linked_pair(api: Api) -> None:
    a = api.default_account()
    b = api.account("Vault")
    transfer_id = api.transfer(a, b, 5000, comment="move")

    rows = legs(api, transfer_id)
    assert len(rows) == 2
    assert {transaction.account_id: transaction.amount for transaction in rows} == {
        a: -5000,
        b: 5000,
    }
    assert all(
        transaction.category_id is None and transaction.source == "transfer" for transaction in rows
    )
    assert sum(transaction.amount for transaction in rows) == 0


def test_failed_link_rolls_back_both_new_legs(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    before = api.snapshot()
    with mock.patch(
        "monori.server.app.routers.transfers.link_pair", side_effect=LinkError("rejected")
    ):
        response = client.post(
            "/api/transfers",
            json={
                "fromAccountId": a,
                "toAccountId": b,
                "amount": 100,
                "date": "2026-01-01T00:00:00",
            },
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "rejected"
    after = api.snapshot()
    assert after.transactions == before.transactions
    assert after.transfers == before.transfers


def test_transfer_shows_up_as_an_entity_in_the_snapshot(api: Api) -> None:
    a = api.default_account()
    b = api.account("Vault")
    transfer_id = api.transfer(a, b, 5000, comment="move")

    entity = next(transfer for transfer in api.snapshot().transfers if transfer.id == transfer_id)
    out_leg, in_leg = (api.tx_by(entity.out_tx_id), api.tx_by(entity.in_tx_id))
    assert out_leg.amount == -5000
    assert out_leg.account_id == a
    assert in_leg.amount == 5000
    assert in_leg.account_id == b
    assert entity.origin == "manual"
    assert entity.note == "move"


def test_transfer_rejects_same_account(api: Api, client: TestClient) -> None:
    a = api.default_account()
    r = client.post(
        "/api/transfers",
        json={"fromAccountId": a, "toAccountId": a, "amount": 100, "date": "2026-01-01T00:00:00"},
    )
    assert r.status_code == 400


def test_transfer_rejects_unknown_account(api: Api, client: TestClient) -> None:
    a = api.default_account()
    r = client.post(
        "/api/transfers",
        json={"fromAccountId": a, "toAccountId": 999, "amount": 100, "date": "2026-01-01T00:00:00"},
    )
    assert r.status_code == 400


def test_transfer_rejects_non_positive_amount(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    r = client.post(
        "/api/transfers",
        json={"fromAccountId": a, "toAccountId": b, "amount": 0, "date": "2026-01-01T00:00:00"},
    )
    assert r.status_code == 422


def test_link_merges_an_existing_pair_without_touching_the_rows(
    api: Api,
    client: TestClient,
) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b)
    before = (api.tx_by(out_id).amount, api.tx_by(in_id).amount)

    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert r.status_code == 200, r.text
    transfer_id = r.json()["transfer_id"]

    assert {transaction.id for transaction in legs(api, transfer_id)} == {out_id, in_id}

    assert (api.tx_by(out_id).amount, api.tx_by(in_id).amount) == before
    assert (
        next(transfer for transfer in api.snapshot().transfers if transfer.id == transfer_id).origin
        == "manual"
    )


def test_link_moves_categories_aside_and_split_gives_them_back(
    api: Api,
    client: TestClient,
) -> None:
    g = api.group("Living")
    cat = api.category("Groceries", g)
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b)
    client.patch(f"/api/transactions/{out_id}", json={"categoryId": cat})

    transfer_id = client.post(
        "/api/transfers/link",
        json={"outTxId": out_id, "inTxId": in_id},
    ).json()["transfer_id"]
    assert api.tx_by(out_id).category_id is None

    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 200
    assert api.tx_by(out_id).category_id == cat


def test_split_keeps_both_transactions(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    transfer_id = api.transfer(a, b, 5000)
    out_id, in_id = (
        transaction.id for transaction in sorted(legs(api, transfer_id), key=lambda row: row.amount)
    )

    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 200
    assert legs(api, transfer_id) == []
    assert not api.snapshot().transfers

    assert api.tx_by(out_id).transfer_id is None
    assert api.tx_by(in_id).transfer_id is None

    assert client.delete(f"/api/transfers/{transfer_id}").status_code == 404


def test_delete_transfer_with_legs_is_atomic(api: Api, client: TestClient) -> None:
    first = api.default_account()
    second = api.account("Vault")
    transfer_id = api.transfer(first, second, 5000)
    leg_ids = [transaction.id for transaction in legs(api, transfer_id)]
    c = connect()
    try:
        if isinstance(c, Connection):
            c.execute(
                "CREATE FUNCTION fail_write() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN RAISE EXCEPTION 'injected'; END; $$"
            )
            c.execute(
                "CREATE TRIGGER fail_second_leg BEFORE DELETE ON transactions "
                f"FOR EACH ROW WHEN (OLD.id={leg_ids[1]}) EXECUTE FUNCTION fail_write()"
            )
        else:
            c.execute(
                f"CREATE TRIGGER fail_second_leg BEFORE DELETE ON transactions"
                f" WHEN OLD.id={leg_ids[1]} BEGIN SELECT RAISE(ABORT, 'injected'); END"
            )
        c.commit()
    finally:
        c.close()

    with pytest.raises(Exception, match="injected"):
        client.delete(f"/api/transfers/{transfer_id}/with-legs")

    assert {transaction.id for transaction in legs(api, transfer_id)} == set(leg_ids)
    assert any(transfer.id == transfer_id for transfer in api.snapshot().transfers)

    c = connect()
    try:
        c.execute(
            "DROP TRIGGER fail_second_leg ON transactions"
            if isinstance(c, Connection)
            else "DROP TRIGGER fail_second_leg"
        )
        c.commit()
    finally:
        c.close()

    response = client.delete(f"/api/transfers/{transfer_id}/with-legs")

    assert response.status_code == 200
    assert response.json() == {"deleted": 2}
    snapshot = api.snapshot()
    assert set(leg_ids).isdisjoint({transaction.id for transaction in snapshot.transactions})
    assert all(transfer.id != transfer_id for transfer in snapshot.transfers)


def test_delete_transfer_with_legs_removes_both_rows(api: Api, client: TestClient) -> None:
    first = api.default_account()
    second = api.account("Vault")
    transfer_id = api.transfer(first, second, 5000)
    leg_ids = {transaction.id for transaction in legs(api, transfer_id)}

    assert client.delete(f"/api/transfers/{transfer_id}/with-legs").status_code == 200
    assert leg_ids.isdisjoint({transaction.id for transaction in api.snapshot().transactions})
    assert client.delete(f"/api/transfers/{transfer_id}/with-legs").status_code == 404


def test_delete_transfer_with_legs_is_user_scoped(api: Api, client: TestClient) -> None:
    transfer_id = api.transfer(api.default_account(), api.account("Vault"), 5000)
    client.headers.update(login_as(client, "other@example.com"))

    assert client.delete(f"/api/transfers/{transfer_id}/with-legs").status_code == 404
    client.headers.update(login_as(client, "tester@example.com"))
    assert len(legs(api, transfer_id)) == 2


def test_delete_transfer_with_legs_rejects_an_incomplete_pair(api: Api, client: TestClient) -> None:
    transfer_id = api.transfer(api.default_account(), api.account("Vault"), 5000)
    leg_id = legs(api, transfer_id)[0].id
    c = connect()
    try:
        c.execute("UPDATE transactions SET transfer_id=NULL WHERE id=?", (leg_id,))
        c.commit()
    finally:
        c.close()

    assert client.delete(f"/api/transfers/{transfer_id}/with-legs").status_code == 409


def test_split_prevents_automatic_but_not_manual_relink(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b)
    [first] = client.post("/api/transfers/detect").json()["merged"]

    assert client.delete(f"/api/transfers/{first['id']}").status_code == 200
    assert client.post("/api/transfers/detect").json() == {"merged": [], "suggested": 0}
    assert api.tx_by(out_id).transfer_id is None
    assert api.tx_by(in_id).transfer_id is None

    second = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert second.status_code == 200
    assert {row.id for row in legs(api, second.json()["transfer_id"])} == {out_id, in_id}


@pytest.mark.parametrize(
    ("amounts", "same_account"),
    [
        ((-5000, -5000), False),
        ((5000, 5000), False),
        ((-5000, 5000), True),
    ],
)
def test_link_rejects_pairs_that_are_not_a_transfer(
    api: Api,
    client: TestClient,
    amounts: tuple[int, int],
    *,
    same_account: bool,
) -> None:
    a = api.default_account()
    b = a if same_account else api.account("Vault")
    out_id = api.tx("2026-03-10T09:00:00", amounts[0], TransactionOptions(account_id=a))
    in_id = api.tx("2026-03-10T18:00:00", amounts[1], TransactionOptions(account_id=b))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert r.status_code == 400


def test_link_rejects_a_leg_already_in_a_transfer(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    third = api.account("Pocket")
    out_id, in_id = pair(api, a, b)
    client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    other = api.tx("2026-03-10T18:00:00", 5000, TransactionOptions(account_id=third))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": other})
    assert r.status_code == 400


def test_link_rejects_another_users_transaction(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b)
    client.headers.update(login_as(client, "other@example.com"))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert r.status_code == 400


def test_detect_merges_a_same_day_pair(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b)

    result = client.post("/api/transfers/detect").json()
    assert result["merged"]
    assert result["merged"][0]["out_tx_id"] == out_id
    assert api.tx_by(in_id).transfer_id == result["merged"][0]["id"]
    assert next(iter(api.snapshot().transfers)).origin == "matched"


def test_detect_leaves_a_distant_pair_as_a_suggestion(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b, dates=("2026-03-10", "2026-03-13"))

    result = client.post("/api/transfers/detect").json()
    assert result["merged"] == []
    assert result["suggested"] == 1

    rows = client.get("/api/transfers/suggestions").json()
    assert [(p["out_tx_id"], p["in_tx_id"]) for p in rows["rows"]] == [(out_id, in_id)]
    assert {t["id"] for t in rows["transactions"]} == {out_id, in_id}


def test_dismissed_suggestions_stop_coming_back(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id, in_id = pair(api, a, b, dates=("2026-03-10", "2026-03-13"))

    client.post("/api/transfers/suggestions/dismiss", json={"outTxId": out_id, "inTxId": in_id})
    assert client.get("/api/transfers/suggestions").json()["rows"] == []
    assert client.post("/api/transfers/detect").json()["suggested"] == 0


def test_detect_leaves_a_disagreeing_same_day_pair_as_a_suggestion(
    api: Api,
    client: TestClient,
) -> None:
    """
    An inflow labeled as a transfer whose true counterpart cannot pair (say,.

    both legs landed on one account) must not swallow a purchase that merely.
    matches the amount — the pair is offered, not merged.
    """
    a = api.default_account()
    b = api.account("Vault")
    out_id = api.tx(
        "2026-03-10T09:00:00",
        -100000,
        TransactionOptions(account_id=a, description="IP Elyan A.Kh"),
    )
    in_id = api.tx(
        "2026-03-10T18:00:00",
        100000,
        TransactionOptions(
            account_id=b,
            description="Transfer between own accounts",
        ),
    )

    result = client.post("/api/transfers/detect").json()
    assert result["merged"] == []
    assert result["suggested"] == 1

    rows = client.get("/api/transfers/suggestions").json()
    assert [(p["out_tx_id"], p["in_tx_id"]) for p in rows["rows"]] == [(out_id, in_id)]
    assert rows["rows"][0]["mismatch"] is True


def test_detect_is_idempotent(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    pair(api, a, b)

    first = client.post("/api/transfers/detect").json()
    second = client.post("/api/transfers/detect").json()
    assert len(first["merged"]) == 1
    assert second["merged"] == []
    assert len(api.snapshot().transfers) == 1


def test_transfers_list_is_scoped_to_the_user(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    api.transfer(a, b, 5000)
    assert len(client.get("/api/transfers").json()["rows"]) == 1

    client.headers.update(login_as(client, "stranger@example.com"))
    assert client.get("/api/transfers").json()["rows"] == []


def test_deleting_one_leg_leaves_no_dangling_transfer_pointer(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    transfer_id = api.transfer(a, b, 5000)
    out_id, in_id = (
        transaction.id for transaction in sorted(legs(api, transfer_id), key=lambda row: row.amount)
    )

    assert client.delete(f"/api/transactions/{out_id}").status_code == 200

    snap = api.snapshot()
    assert snap.transfers == []
    survivor = next(transaction for transaction in snap.transactions if transaction.id == in_id)
    assert survivor.transfer_id is None


def test_bulk_delete_of_one_leg_also_frees_the_other(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    transfer_id = api.transfer(a, b, 5000)
    out_id, in_id = (
        transaction.id for transaction in sorted(legs(api, transfer_id), key=lambda row: row.amount)
    )

    r = client.post("/api/transactions/bulk", json={"action": "delete", "ids": [out_id]})
    assert r.status_code == 200

    snap = api.snapshot()
    assert snap.transfers == []
    assert (
        next(
            transaction for transaction in snap.transactions if transaction.id == in_id
        ).transfer_id
        is None
    )


def test_deleting_a_leg_restores_the_partner_category(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    group = api.group("Daily")
    cat = api.category("Groceries", group)
    out_id, in_id = pair(api, a, b)
    r = client.patch(f"/api/transactions/{out_id}", json={"categoryId": cat})
    assert r.status_code == 200, r.text
    assert (
        client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id}).status_code
        == 200
    )

    client.delete(f"/api/transactions/{in_id}")

    survivor = next(
        transaction for transaction in api.snapshot().transactions if transaction.id == out_id
    )
    assert survivor.category_id == cat


def test_link_reports_an_unknown_transaction_by_message(api: Api, client: TestClient) -> None:
    a = api.default_account()
    out_id = api.tx("2026-03-10T09:00:00", -5000, TransactionOptions(account_id=a))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": 999999})
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown transaction"


def test_link_reports_two_outflows_by_message(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    out_id = api.tx("2026-03-10T09:00:00", -5000, TransactionOptions(account_id=a))
    in_id = api.tx("2026-03-10T18:00:00", -5000, TransactionOptions(account_id=b))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert r.status_code == 400
    assert r.json()["detail"] == "a transfer needs one outflow and one inflow"


def test_link_reports_same_account_by_message(api: Api, client: TestClient) -> None:
    a = api.default_account()
    out_id = api.tx("2026-03-10T09:00:00", -5000, TransactionOptions(account_id=a))
    in_id = api.tx("2026-03-10T18:00:00", 5000, TransactionOptions(account_id=a))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    assert r.status_code == 400
    assert r.json()["detail"] == "both legs are on the same account"


def test_link_reports_an_already_linked_leg_by_message(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    third = api.account("Pocket")
    out_id, in_id = pair(api, a, b)
    client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": in_id})
    other = api.tx("2026-03-10T18:00:00", 5000, TransactionOptions(account_id=third))
    r = client.post("/api/transfers/link", json={"outTxId": out_id, "inTxId": other})
    assert r.status_code == 400
    assert r.json()["detail"] == "already part of a transfer"


def test_dismiss_reports_an_unknown_transaction_by_message(api: Api, client: TestClient) -> None:
    a = api.default_account()
    out_id = api.tx("2026-03-10T09:00:00", -5000, TransactionOptions(account_id=a))
    r = client.post(
        "/api/transfers/suggestions/dismiss",
        json={"outTxId": out_id, "inTxId": 999999},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown transaction"


def test_transfer_created_at_is_a_full_iso_timestamp(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    api.transfer(a, b, 5000)
    row = client.get("/api/transfers").json()["rows"][0]
    assert "created_at" in row
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", row["created_at"])


def test_detection_never_pairs_a_reconcile_adjustment(api: Api, client: TestClient) -> None:
    """
    A reconcile adjustment is bookkeeping: it exists to bend a balance to the.

    bank's figure, not because money moved anywhere. Matching it against a.
    real transaction would merge fiction with fact.
    """
    a = api.default_account()
    b = api.account("Vault")
    api.tx("2026-03-10T09:00:00", -5000, TransactionOptions(account_id=a))
    r = client.post(f"/api/accounts/{b}/reconcile", json={"actualBalance": 5000})
    assert r.status_code == 200
    assert r.json()["delta"] == 5000

    result = client.post("/api/transfers/detect").json()
    assert result["merged"] == []
    assert result["suggested"] == 0
    assert client.get("/api/transfers/suggestions").json()["rows"] == []


def test_review_same_account_transfer_and_correct_atomically(api: Api, client: TestClient) -> None:
    a = api.default_account()
    b = api.account("Vault")
    options = TransactionOptions(account_id=a, description="Между своими счетами")
    out = api.tx("2026-05-02T09:00:00", -1317900, options)
    incoming = api.tx("2026-05-02T09:01:00", 1317900, options)
    body = {"outTxId": out, "inTxId": incoming}
    assert client.post("/api/transfers/detect").json()["merged"] == []
    assert client.get("/api/transfers/suggestions").json()["rows"] == []
    url = "/api/transfers/suggestions?reviewAccounts=true"
    rows = client.get(url).json()["rows"]
    assert [(row["out_tx_id"], row["in_tx_id"]) for row in rows] == [(out, incoming)]
    reviewed = {**body, "originalAccounts": [a, a], "accountNames": [api.acct(a).name, "Vault"]}
    for patch in [
        {"fromAccountId": b, "toAccountId": -1, "accountNames": ["Vault", "Missing"]},
        {"toAccountId": b, "originalAccounts": [b, a]},
        {"toAccountId": b, "accountNames": [api.acct(a).name, "Replaced"]},
    ]:
        failed = client.post("/api/transfers/link", json={**reviewed, **patch})
        assert failed.status_code == 400
        assert api.tx_by(out).account_id == a
    linked = client.post("/api/transfers/link", json={**reviewed, "toAccountId": b})
    assert linked.status_code == 200
    assert api.tx_by(incoming).account_id == b
    assert {t.id for t in legs(api, linked.json()["transfer_id"])} == {out, incoming}
    assert client.get(url).json()["rows"] == []


def test_unequal_manual_pair_remains_exportable(api: Api, client: TestClient) -> None:
    source = api.default_account()
    target = api.account("Savings")
    debit = api.tx("2026-01-31T12:00:00", -500, TransactionOptions(account_id=source))
    credit = api.tx("2026-02-01T10:00:00", 490, TransactionOptions(account_id=target))
    linked = client.post("/api/transfers/link", json={"outTxId": debit, "inTxId": credit})
    assert linked.status_code == 200
    assert sorted(t.amount for t in legs(api, linked.json()["transfer_id"])) == [-500, 490]
    assert client.get("/api/export/xlsx").status_code == 200


@pytest.mark.parametrize("hidden", [(True, False), (False, True), (True, True)])
def test_projection_omits_transfers_with_hidden_legs(
    api: Api, client: TestClient, hidden: tuple[bool, bool]
) -> None:
    first = api.default_account()
    second = api.account("Vault")
    affected = api.transfer(first, second, 5000)
    visible = api.transfer(first, second, 7000)
    c = connect()
    try:
        c.execute(
            "UPDATE transactions SET hidden=CASE WHEN amount<0 THEN ? ELSE ? END"
            " WHERE transfer_id=?",
            (int(hidden[0]), int(hidden[1]), affected),
        )
        c.commit()
    finally:
        c.close()

    snapshot = api.snapshot()
    assert [pair.id for pair in snapshot.transfers] == [visible]
    assert len(snapshot.transactions) == 4 - sum(hidden)
    assert len(client.get("/api/transfers").json()["rows"]) == 2
    assert client.get("/api/budgets/view?floor=2020&year=2026").status_code == 200
