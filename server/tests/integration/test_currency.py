# Copyright (c) 2026
import sqlite3
from typing import Never

import httpx
import pytest
from fastapi.testclient import TestClient

from monori.server.app import db
from monori.server.app.rates import store_rates
from monori.server.app.routers import auth_router
from monori.server.app.routers import rates as rates_router
from monori.server.tests.conftest import AccountOptions, Api, TransactionOptions, login_as

pytestmark = pytest.mark.integration

RATE_DAY = "2026-07-01"
TESTER = "tester@example.com"


@pytest.fixture
def admin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """
    Return the same signed-in user with administrator access.

    Rates are one shared table, so setting one is an admin's job; the flag is
    re-synced from ``MONORI_ADMIN_EMAILS`` on every login.
    """
    monkeypatch.setenv("MONORI_ADMIN_EMAILS", TESTER)
    client.headers.update(login_as(client, TESTER))
    return client


def _set_rate(
    admin: TestClient, code: str, rub_per_unit: float, day: str = RATE_DAY
) -> dict[str, str | int]:
    r = admin.put(f"/api/rates/{code}", json={"day": day, "rubPerUnit": rub_per_unit})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_transaction_inherits_its_account_currency(api: Api) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))
    assert api.tx_by(tx).currency == "GEL"


def test_a_transaction_may_name_a_currency_of_its_own(api: Api) -> None:
    """
    Ensure a transaction can override its account currency.

    The row records what was spent rather than inheriting a label permanently.
    """
    rubles = api.default_account()
    tx = api.tx(
        "2026-07-05T10:00:00",
        -10000,
        TransactionOptions(account_id=rubles, currency="usd"),
    )
    assert api.tx_by(tx).currency == "USD"


def test_an_unknown_currency_is_rejected(client: TestClient, api: Api) -> None:
    r = client.post(
        "/api/transactions",
        json={
            "date": "2026-07-05T10:00:00",
            "amount": -100,
            "accountId": api.default_account(),
            "currency": "XYZ",
        },
    )
    assert r.status_code == 400
    assert "XYZ" in r.json()["detail"]


def test_base_amount_is_the_row_converted_into_the_reporting_currency(
    admin: TestClient, api: Api
) -> None:
    _set_rate(admin, "GEL", 30.0)
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))
    row = api.tx_by(tx)
    assert row.amount == -10000
    assert row.base_amount == -300000


def test_base_amount_of_the_reporting_currency_is_the_amount_itself(api: Api) -> None:
    tx = api.tx("2026-07-05T10:00:00", -12345)
    row = api.tx_by(tx)
    assert row.base_amount == row.amount == -12345


def test_switching_the_reporting_currency_reprices_the_ledger(admin: TestClient, api: Api) -> None:
    _set_rate(admin, "GEL", 30.0)
    _set_rate(admin, "USD", 90.0)
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -30000, TransactionOptions(account_id=lari))
    assert api.tx_by(tx).base_amount == -900000

    r = admin.patch("/api/auth/me", json={"baseCurrency": "USD"})
    assert r.status_code == 200, r.text
    assert r.json()["baseCurrency"] == "USD"
    assert api.tx_by(tx).base_amount == -10000
    assert api.tx_by(tx).amount == -30000
    assert api.snapshot().base_currency == "USD"


def test_switching_to_an_unknown_reporting_currency_is_rejected(client: TestClient) -> None:
    assert client.patch("/api/auth/me", json={"baseCurrency": "XYZ"}).status_code == 400


def test_switching_reporting_currency_converts_budgets_and_goals(
    admin: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth_router, "today_iso", lambda: RATE_DAY)
    _set_rate(admin, "USD", 90.0)
    goal = admin.post(
        "/api/categories",
        json={
            "name": "House",
            "groupId": api.group("Plans", kind="goal"),
            "goalTarget": 9000,
            "goalTargetDate": "2027-01-01",
        },
    )
    assert goal.status_code == 200, goal.text
    category_id = goal.json()["id"]
    budget = admin.put(
        "/api/budgets",
        json={"categoryId": category_id, "year": 2026, "month": 7, "amount": 9000},
    )
    assert budget.status_code == 200, budget.text

    changed = admin.patch("/api/auth/me", json={"baseCurrency": "USD"})

    assert changed.status_code == 200, changed.text
    snapshot = admin.get("/api/snapshot").json()
    assert snapshot["baseCurrency"] == "USD"
    assert snapshot["budgets"][0]["amount"] == 100
    category = next(row for row in snapshot["categories"] if row["id"] == category_id)
    assert category["goalTarget"] == 100


def test_reporting_currency_failure_rolls_back_plans(
    admin: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth_router, "today_iso", lambda: "2020-01-01")
    goal = admin.post(
        "/api/categories",
        json={
            "name": "House",
            "groupId": api.group("Plans", kind="goal"),
            "goalTarget": 9000,
            "goalTargetDate": "2027-01-01",
        },
    )
    assert goal.status_code == 200, goal.text
    category_id = goal.json()["id"]
    budget = admin.put(
        "/api/budgets",
        json={"categoryId": category_id, "year": 2026, "month": 7, "amount": 9000},
    )
    assert budget.status_code == 200, budget.text

    failed = admin.patch("/api/auth/me", json={"baseCurrency": "USD"})

    assert failed.status_code == 400, failed.text
    snapshot = admin.get("/api/snapshot").json()
    assert snapshot["baseCurrency"] == "RUB"
    assert snapshot["budgets"][0]["amount"] == 9000
    category = next(row for row in snapshot["categories"] if row["id"] == category_id)
    assert category["goalTarget"] == 9000


def test_correcting_a_rate_reprices_what_it_priced(admin: TestClient, api: Api) -> None:
    _set_rate(admin, "GEL", 30.0)
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))
    assert api.tx_by(tx).base_amount == -300000
    assert _set_rate(admin, "GEL", 40.0)["repriced"] == 1
    assert api.tx_by(tx).base_amount == -400000


def test_refresh_pulls_the_feed_and_reprices(
    admin: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))

    def fake_refresh(
        c: sqlite3.Connection,
        day: str | None = None,
        client: httpx.Client | None = None,
    ) -> int:
        del client
        return store_rates(c, day or RATE_DAY, {"GEL": 25.0})

    def fake_backfill(_c: sqlite3.Connection, days: int) -> int:
        return days

    monkeypatch.setattr(rates_router, "refresh", fake_refresh)
    monkeypatch.setattr(rates_router, "backfill", fake_backfill)

    body = admin.post("/api/rates/refresh?days=3").json()
    assert body["stored"] == 1
    assert body["days"] == 4
    assert body["repriced"] == 1
    assert api.tx_by(tx).base_amount == -250000


def test_refresh_reports_an_unreachable_feed_as_a_bad_gateway(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(
        _c: sqlite3.Connection,
        day: str | None = None,
        client: httpx.Client | None = None,
    ) -> Never:
        del day, client
        msg = "offline"
        raise httpx.ConnectError(msg)

    monkeypatch.setattr(rates_router, "refresh", explode)
    r = admin.post("/api/rates/refresh")
    assert r.status_code == 502
    assert "rate feed" in r.json()["detail"]


def test_a_rate_may_not_be_set_for_the_pivot_itself(admin: TestClient) -> None:
    r = admin.put("/api/rates/RUB", json={"rubPerUnit": 2.0})
    assert r.status_code == 400


def test_a_malformed_day_is_rejected_rather_than_sorted_wrongly(admin: TestClient) -> None:
    """
    Reject a malformed exchange-rate day.

    Rates are looked up by comparing the day as text, which only orders
    correctly for ISO dates — a malformed one would silently return a rate from
    the wrong day.
    """
    assert (
        admin.put("/api/rates/USD", json={"day": "01/07/2026", "rubPerUnit": 80}).status_code == 400
    )
    assert admin.get("/api/rates?day=yesterday").status_code == 400


def test_setting_a_rate_is_not_an_ordinary_user_business(client: TestClient) -> None:
    """
    Restrict shared exchange-rate changes to administrators.

    One shared table with no owner column: a hand-set rate moves every user's
    totals, so it is an admin's call. The per-user case — my bank converted at
    its own rate — is recorded on the transfer instead.
    """
    assert client.put("/api/rates/USD", json={"rubPerUnit": 80}).status_code == 403
    assert client.post("/api/rates/refresh").status_code == 403
    assert client.get("/api/rates").status_code == 200


def test_rates_endpoint_serves_the_registry_and_the_quotes(client: TestClient) -> None:
    body = client.get("/api/rates").json()
    assert body["baseCurrency"] == "RUB"
    codes = {c["code"] for c in body["currencies"]}
    assert {"RUB", "USD", "GEL"} <= codes
    assert {r["code"] for r in body["rates"]} == codes
    assert all(c["minorUnits"] == 2 for c in body["currencies"])


def test_two_currencies_with_the_same_amount_are_not_each_other_duplicate(
    client: TestClient, api: Api
) -> None:
    """
    Keep currency in the dedup fingerprint.

    One hundred lari and one hundred rubles on the
    same day with the same description are different money, and an import that
    collapsed one into the other would lose it silently.
    """
    account = api.default_account()
    api.tx(
        "2026-07-05T10:00:00", -10000, TransactionOptions(account_id=account, description="Coffee")
    )
    api.tx(
        "2026-07-05T10:00:00",
        -10000,
        TransactionOptions(account_id=account, description="Coffee", currency="GEL"),
    )
    rows = client.post(
        "/api/import/commit",
        json={
            "accountId": account,
            "rows": [
                {
                    "date": "2026-07-05T10:00:00",
                    "amount": -10000,
                    "description": "Coffee",
                    "currency": "RUB",
                }
            ],
        },
    ).json()
    assert rows == {
        "inserted": 0,
        "skipped": 1,
        "transfersMerged": 0,
        "transfersSuggested": 0,
    }


def test_a_transfer_between_two_currencies_carries_each_leg_in_its_own(
    admin: TestClient, api: Api
) -> None:
    _set_rate(admin, "GEL", 30.0)
    rubles = api.default_account()
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    api.transfer(rubles, lari, 300000, date="2026-07-05T12:00:00")
    legs = {t.account_id: t for t in api.snapshot().transactions}
    assert legs[rubles].amount == -300000
    assert legs[rubles].currency == "RUB"
    assert legs[lari].amount == 10000
    assert legs[lari].currency == "GEL"
    assert legs[lari].base_amount == -legs[rubles].base_amount


@pytest.mark.parametrize("amount", [-10000, 10000])
def test_convert_transaction_prices_only_the_new_leg_at_the_original_date(
    admin: TestClient, api: Api, amount: int
) -> None:
    _set_rate(admin, "USD", 90.0)
    _set_rate(admin, "GEL", 30.0)
    _set_rate(admin, "GEL", 45.0, "2026-07-06")
    other = api.account("Lari", AccountOptions(currency="GEL"))
    original_id = api.tx("2026-07-05T12:00:00", amount, TransactionOptions(currency="USD"))

    response = admin.post(
        f"/api/transfers/from-transaction/{original_id}", json={"accountId": other}
    )

    assert response.status_code == 200, response.text
    original = api.tx_by(original_id)
    paired = next(t for t in api.snapshot().transactions if t.account_id == other)
    assert (original.currency, original.amount, original.base_amount) == (
        "USD",
        amount,
        90 * amount,
    )
    assert (paired.currency, paired.amount, paired.base_amount) == (
        "GEL",
        -3 * amount,
        -90 * amount,
    )
    assert paired.transfer_id == original.transfer_id == response.json()["transfer_id"]


def test_convert_transaction_rejects_an_opposite_leg_rounded_to_zero(
    client: TestClient, api: Api
) -> None:
    other = api.account("Dollars", AccountOptions(currency="USD"))
    original = api.tx("2026-07-05T12:00:00", -1)
    before = api.snapshot()
    response = client.post(f"/api/transfers/from-transaction/{original}", json={"accountId": other})
    assert response.status_code == 422
    assert api.snapshot() == before


def test_transfer_account_correction_rolls_back_if_the_new_account_cannot_be_valued(
    client: TestClient, api: Api
) -> None:
    account = api.default_account()
    dollars = api.account("Dollars", AccountOptions(currency="USD"))
    outgoing = api.tx("2020-01-01", -100)
    incoming = api.tx("2020-01-01", 100)
    before = api.snapshot()
    failed = client.post(
        "/api/transfers/link",
        json={
            "outTxId": outgoing,
            "inTxId": incoming,
            "originalAccounts": [account, account],
            "accountNames": [api.acct(account).name, "Dollars"],
            "toAccountId": dollars,
        },
    )
    assert failed.status_code == 400
    assert failed.json()["detail"] == "no exchange rate for USD"
    assert api.snapshot() == before


def test_a_stated_landing_amount_beats_the_published_rate(admin: TestClient, api: Api) -> None:
    """
    Prefer the transfer's stated landing amount.

    A bank converts at its own rate, not the central bank's. What the person saw
    arrive is the truth.
    """
    _set_rate(admin, "GEL", 30.0)
    rubles = api.default_account()
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    response = api.client.post(
        "/api/transfers",
        json={
            "fromAccountId": rubles,
            "toAccountId": lari,
            "amount": 300000,
            "toAmount": 9500,
            "date": "2026-07-05T12:00:00",
        },
    )
    assert response.status_code == 200, response.text
    legs = {t.account_id: t for t in api.snapshot().transactions}
    assert legs[lari].amount == 9500


def test_a_landing_amount_is_meaningless_within_one_currency(client: TestClient, api: Api) -> None:
    rubles = api.default_account()
    savings = api.account("Savings", AccountOptions(currency="RUB"))
    r = client.post(
        "/api/transfers",
        json={
            "fromAccountId": rubles,
            "toAccountId": savings,
            "amount": 50000,
            "toAmount": 40000,
            "date": "2026-07-05T12:00:00",
        },
    )
    assert r.status_code == 400
    assert "two currencies" in r.json()["detail"]


def test_an_unknown_statement_currency_is_rejected(client: TestClient, api: Api) -> None:
    account = api.default_account()
    rows = [{"date": "2026-07-05T10:00:00", "amount": -10000, "currency": "XYZ"}]
    r = client.post("/api/import/commit", json={"accountId": account, "rows": rows})
    assert r.status_code == 400, r.text
    assert "unknown currency" in r.json()["detail"]
    assert api.snapshot().transactions == []


def test_same_currency_transfers_still_have_equal_legs(api: Api) -> None:
    rubles = api.default_account()
    savings = api.account("Savings", AccountOptions(currency="RUB"))
    api.transfer(rubles, savings, 50000)
    legs = {t.account_id: t.amount for t in api.snapshot().transactions}
    assert legs[rubles] == -50000
    assert legs[savings] == 50000


def test_auto_detection_never_pairs_two_currencies(client: TestClient, api: Api) -> None:
    """
    Avoid matching equal amounts in different currencies.

    Same day, same magnitude, opposite signs, different accounts — the only
    thing keeping these apart is that they are not the same money.
    """
    rubles = api.default_account()
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    api.tx(
        "2026-07-05T10:00:00", -10000, TransactionOptions(account_id=rubles, description="Перевод")
    )
    api.tx("2026-07-05T11:00:00", 10000, TransactionOptions(account_id=lari, description="Перевод"))
    assert client.post("/api/transfers/detect").json() == {"merged": [], "suggested": 0}


def test_moving_a_transaction_does_not_re_denominate_it(client: TestClient, api: Api) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    tx = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))
    moved = client.patch(f"/api/transactions/{tx}", json={"accountId": api.default_account()})
    assert moved.status_code == 200, moved.text
    assert api.tx_by(tx).currency == "GEL"


def test_changing_an_account_currency_leaves_its_history_alone(
    client: TestClient, api: Api
) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    old = api.tx("2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari))
    changed = client.patch(f"/api/accounts/{lari}", json={"currency": "USD"})
    assert changed.status_code == 200, changed.text
    fresh = api.tx("2026-07-06T10:00:00", -20000, TransactionOptions(account_id=lari))
    assert api.tx_by(old).currency == "GEL"
    assert api.tx_by(fresh).currency == "USD"


def test_a_reconcile_adjustment_is_posted_in_the_account_currency(
    client: TestClient, api: Api
) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    groceries = api.category("Groceries", api.group("Needs"))
    api.tx(
        "2026-07-05T10:00:00", -10000, TransactionOptions(account_id=lari, category_id=groceries)
    )
    r = client.post(f"/api/accounts/{lari}/reconcile", json={"actualBalance": -15000})
    assert r.status_code == 200, r.text
    adjustment = next(
        t for t in api.snapshot().transactions if t.account_id == lari and t.source == "adjustment"
    )
    assert adjustment.currency == "GEL"
    assert adjustment.amount == -5000


def test_reconcile_converts_transaction_overrides_to_account_currency(
    admin: TestClient, api: Api
) -> None:
    """
    A USD row on a GEL account contributes its GEL value, not its raw number.
    """
    _set_rate(admin, "GEL", 30.0)
    _set_rate(admin, "USD", 90.0)
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    groceries = api.category("Groceries", api.group("Needs"))
    api.tx(
        "2026-07-05T10:00:00",
        -10000,
        TransactionOptions(account_id=lari, category_id=groceries, currency="USD"),
    )

    response = admin.post(f"/api/accounts/{lari}/reconcile", json={"actualBalance": -35000})

    assert response.status_code == 200, response.text
    assert response.json()["delta"] == -5000
    adjustment = next(
        t for t in api.snapshot().transactions if t.account_id == lari and t.source == "adjustment"
    )
    assert adjustment.currency == "GEL"
    assert adjustment.amount == -5000


def test_an_unknown_account_currency_is_rejected(client: TestClient) -> None:
    r = client.post("/api/accounts", json={"name": "Dogecoin", "currency": "DOGE"})
    assert r.status_code == 400


@pytest.mark.parametrize("received", [0, -1])
def test_cross_currency_transfer_rejects_nonpositive_received_amount(
    api: Api,
    client: TestClient,
    received: int,
) -> None:
    account = api.account("Foreign", AccountOptions(currency="USD"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": api.default_account(),
            "toAccountId": account,
            "amount": 100,
            "toAmount": received,
            "date": "2026-07-01T12:00:00",
        },
    )
    assert response.status_code == 422
    assert api.snapshot().transactions == []


def test_transfer_without_historical_rate_returns_actionable_error(
    api: Api,
    client: TestClient,
) -> None:
    account = api.account("Foreign", AccountOptions(currency="USD"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": api.default_account(),
            "toAccountId": account,
            "amount": 100,
            "date": "2020-01-01T12:00:00",
        },
    )
    assert response.status_code == 400
    assert "state the amount that arrived" in response.json()["detail"]
    assert api.snapshot().transactions == []


def test_cross_currency_transfer_rejects_a_received_amount_rounded_to_zero(
    api: Api, client: TestClient
) -> None:
    account = api.account("Foreign", AccountOptions(currency="USD"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": api.default_account(),
            "toAccountId": account,
            "amount": 1,
            "date": "2026-07-01T12:00:00",
        },
    )
    assert response.status_code == 422
    assert "state the amount that arrived" in response.json()["detail"]
    assert api.snapshot().transactions == []


def test_reporting_currency_uses_the_value_committed_before_its_write_lock(
    admin: TestClient, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth_router, "today_iso", lambda: RATE_DAY)
    _set_rate(admin, "USD", 90.0)
    _set_rate(admin, "GEL", 30.0)
    uid = admin.get("/api/auth/me").json()["id"]
    goal = admin.post(
        "/api/categories",
        json={
            "name": "House",
            "groupId": api.group("Concurrent plans", kind="goal"),
            "goalTarget": 9000,
            "goalTargetDate": "2027-01-01",
        },
    )
    assert goal.status_code == 200, goal.text
    category_id = goal.json()["id"]
    response = admin.put(
        "/api/budgets",
        json={"categoryId": category_id, "year": 2026, "month": 7, "amount": 9000},
    )
    assert response.status_code == 200, response.text
    reserve = auth_router.begin_write
    interleaved: list[bool] = []

    def prior_request_commits_then_lock(connection: sqlite3.Connection) -> None:
        other = auth_router.conn()
        try:
            other.execute("UPDATE users SET base_currency='USD' WHERE id=?", (uid,))
            other.execute("UPDATE budgets SET amount=100 WHERE category_id=?", (category_id,))
            other.execute("UPDATE categories SET goal_target=100 WHERE id=?", (category_id,))
            other.commit()
        finally:
            other.close()
        interleaved.append(True)
        reserve(connection)

    monkeypatch.setattr(auth_router, "begin_write", prior_request_commits_then_lock)
    changed = admin.patch("/api/auth/me", json={"baseCurrency": "GEL"})
    assert changed.status_code == 200, changed.text
    assert interleaved == [True]
    snapshot = api.snapshot()
    assert snapshot.base_currency == "GEL"
    assert snapshot.budgets[0].amount == 300
    category = next(row for row in snapshot.categories if row.id == category_id)
    assert category.goal_target == 300


@pytest.mark.parametrize("sent", [0, -8000000])
def test_cross_currency_transfer_rejects_nonpositive_sent_amount(
    api: Api,
    client: TestClient,
    sent: int,
) -> None:
    account = api.account("Dollar account", AccountOptions(currency="USD"))
    response = client.post(
        "/api/transfers",
        json={
            "fromAccountId": api.default_account(),
            "toAccountId": account,
            "amount": sent,
            "toAmount": 100000,
            "date": "2026-07-01T12:00:00",
        },
    )
    assert response.status_code == 422
    assert api.snapshot().transactions == []


def test_refunds_only_link_amounts_in_the_same_currency(api: Api, client: TestClient) -> None:
    purchase = api.tx(
        "2026-07-01T12:00:00",
        -10000,
        TransactionOptions(currency="USD", description="Shop"),
    )
    refund = api.tx(
        "2026-07-02T12:00:00",
        100,
        TransactionOptions(currency="RUB", description="Shop refund"),
    )
    response = client.get(f"/api/transactions/{refund}/refund-suggestions?include_all=true")
    assert response.status_code == 200
    assert response.json()["rows"] == []
    assert (
        client.put(
            f"/api/transactions/{refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 400
    )
    assert client.patch(f"/api/transactions/{refund}", json={"currency": "USD"}).status_code == 200
    assert (
        client.put(
            f"/api/transactions/{refund}/refund",
            json={"originalId": purchase},
        ).status_code
        == 200
    )
    for transaction in (purchase, refund):
        assert (
            client.patch(
                f"/api/transactions/{transaction}",
                json={"currency": "RUB"},
            ).status_code
            == 400
        )


def test_refunds_can_match_across_accounts_when_transaction_currencies_agree(
    api: Api, client: TestClient
) -> None:
    other = api.account("Dollars", AccountOptions(currency="USD"))
    purchase = api.tx("2026-07-01", -100, TransactionOptions(currency="USD"))
    refund = api.tx("2026-07-02", 100, TransactionOptions(account_id=other))
    suggestions = client.get(f"/api/transactions/{refund}/refund-suggestions")
    assert [row["id"] for row in suggestions.json()["rows"]] == [purchase]
    response = client.put(f"/api/transactions/{refund}/refund", json={"originalId": purchase})
    assert response.status_code == 200, response.text
    assert api.tx_by(refund).refund_of_id == purchase


def test_a_linked_transfer_leg_refuses_to_change_currency(
    admin: TestClient, api: Api, client: TestClient
) -> None:
    _set_rate(admin, "GEL", 30.0)
    rubles = api.default_account()
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    api.transfer(rubles, lari, 300000, date="2026-07-05T12:00:00")
    legs = {t.account_id: t for t in api.snapshot().transactions}
    before = {account: (t.amount, t.currency) for account, t in legs.items()}

    failed = client.patch(f"/api/transactions/{legs[lari].id}", json={"currency": "RUB"})

    assert failed.status_code == 400
    assert (
        failed.json()["detail"]
        == "a linked transfer leg keeps its currency; delete the transfer instead"
    )
    after = {t.account_id: (t.amount, t.currency) for t in api.snapshot().transactions}
    assert after == before


def test_normalizing_a_legacy_currency_does_not_relabel_the_opening_balance(
    api: Api, client: TestClient
) -> None:
    account = api.account("Dollars", AccountOptions(currency="USD", opening_balance=1000))
    c = db.connect()
    try:
        c.execute("UPDATE accounts SET currency=' usd ' WHERE id=?", (account,))
        c.commit()
    finally:
        c.close()
    response = client.patch(f"/api/accounts/{account}", json={"currency": "USD"})
    assert response.status_code == 200, response.text
    assert api.acct(account).currency == "USD"


def test_an_account_with_a_nonzero_opening_balance_refuses_a_currency_relabel(
    api: Api, client: TestClient
) -> None:
    dollars = api.account("Dollars", AccountOptions(currency="USD", opening_balance=1000))

    relabel = client.patch(f"/api/accounts/{dollars}", json={"currency": "EUR"})
    only_label = client.patch(f"/api/accounts/{dollars}", json={"icon": "bank"})

    assert relabel.status_code == 400
    assert "instead of relabelling" in relabel.json()["detail"]
    assert only_label.status_code == 200
    assert api.acct(dollars).currency == "USD"


def test_an_account_with_a_reconcile_receipt_refuses_a_currency_relabel(
    api: Api, client: TestClient
) -> None:
    lari = api.account("Lari", AccountOptions(currency="GEL"))
    api.tx("2026-07-05T12:00:00", -10000, TransactionOptions(account_id=lari))
    reconciled = client.post(f"/api/accounts/{lari}/reconcile", json={"actualBalance": -10000})
    assert reconciled.status_code == 200, reconciled.text

    relabel = client.patch(f"/api/accounts/{lari}", json={"currency": "USD"})

    assert relabel.status_code == 400
    assert "instead of relabelling" in relabel.json()["detail"]
    assert api.acct(lari).currency == "GEL"
