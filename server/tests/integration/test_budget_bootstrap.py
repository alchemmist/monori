# Copyright (c) 2026
import json
import struct
from unittest.mock import Mock

import monori_mfk
import pytest
from fastapi.testclient import TestClient

from monori.server.app.routers import budgets
from monori.server.tests.conftest import Api, TransactionOptions

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("floor", [2020, 2026])
def test_bootstrap_table_and_basis_share_the_snapshot(
    api: Api, client: TestClient, floor: int
) -> None:
    group = api.group("Living")
    category = api.category("Food", group)
    api.tx("2026-01-03", -250, TransactionOptions(category_id=category))
    client.put(
        "/api/budgets", json={"categoryId": category, "year": 2026, "month": 1, "amount": 800}
    )
    url = f"/api/budgets/view?floor={floor}&year=2026"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert (
        response.headers["x-monori-cursor"]
        == client.get("/api/snapshot").headers["x-monori-cursor"]
    )
    data = response.content
    assert data[:4] == b"MBV2"
    meta_size, table_size, packet_size = struct.unpack_from("<III", data, 4)
    assert len(data) == 16 + meta_size + table_size + packet_size
    metadata = json.loads(data[16 : 16 + meta_size])
    assert metadata["year"] == 2026
    assert "transactions" not in metadata
    assert "transfers" not in metadata
    table_bytes = data[16 + meta_size : 16 + meta_size + table_size]
    packet = data[16 + meta_size + table_size :]
    assert packet == client.get(f"/api/budgets/basis?floor={floor}-01").content
    assert table_bytes == monori_mfk.budget_table(packet, 2026)
    table = [item[0] for item in struct.iter_unpack("<q", table_bytes)]
    assert table[:5] == [1, 1, 1, category, group]
    months = 12 if floor == 2026 else 24
    assert len(table) == 5 + months * 13
    january = 5 + (months - 12) * 13
    assert table[january : january + 4] == [800, -250, 550, 250]
    assert client.get(url).content == data
    assert "cache;desc=hit" in client.get(url).headers["server-timing"]
    alternate = client.get(f"/api/budgets/view?floor={floor}&year=2027")
    assert alternate.status_code == 200
    assert alternate.content != data
    assert client.get(f"/api/budgets/view?floor={floor}").content.startswith(b"MBV1")
    client.put(
        "/api/budgets", json={"categoryId": category, "year": 2026, "month": 1, "amount": 900}
    )
    assert client.get(url).content != data
    client.headers.clear()
    assert client.get(url).status_code == 401


def test_bootstrap_rejects_year_before_basis(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(budgets, "_VIEWS", {})
    response = client.get("/api/budgets/view?floor=2026&year=2025")
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid_range"}
    assert client.get("/api/budgets/view?floor=2026&year=2026").content.startswith(b"MBV2")


def test_busy_bootstrap_falls_back_without_caching_or_releasing_another_projection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(budgets, "_VIEWS", {})
    slot = Mock()
    slot.acquire.return_value = False
    url = "/api/budgets/view?floor=2026&year=2026"
    with monkeypatch.context() as busy:
        busy.setattr(budgets, "_TABLE_LOCK", slot)
        response = client.get(url)
        assert response.status_code == 200
        assert response.content.startswith(b"MBV1")
        size = int.from_bytes(response.content[4:8], "little")
        assert (
            response.content[8 + size :] == client.get("/api/budgets/basis?floor=2026-01").content
        )
        assert client.get("/api/budgets/view?floor=2026").content.startswith(b"MBV1")
        slot.acquire.assert_called_once_with(blocking=False)
        slot.release.assert_not_called()
    retry = client.get(url)
    assert retry.content.startswith(b"MBV2")
    assert "cache;desc=miss" in retry.headers["server-timing"]
    assert "cache;desc=hit" in client.get(url).headers["server-timing"]


def test_native_bootstrap_rejects_partial_year_and_invalid_packet() -> None:
    with pytest.raises(ValueError, match="invalid_basis"):
        monori_mfk.budget_table(b"invalid", 2026)
    packet = monori_mfk.budget_basis(
        b'{"accounts":[],"groups":[],"categories":[],"transactions":[],"transfers":[],"budgets":[]}',
        "2026-02",
    )
    with pytest.raises(ValueError, match="invalid_range"):
        monori_mfk.budget_table(packet, 2026)


def test_warm_grid_restates_purchase_after_late_refund_and_backdate(
    api: Api, client: TestClient
) -> None:
    category = api.category("Food", api.group("Living"))
    purchase = api.tx("2024-01-01", -500, TransactionOptions(category_id=category))
    refund = api.tx("2024-02-29", 200)
    url = "/api/budgets/view?floor=2023&year=2024"

    def spending() -> tuple[int, int, int]:
        """
        Read the category outflow for December through February.

        With one category and one group, the grid has five header words and
        thirteen words per month. Outflow is the second word of each month.
        """
        frame = client.get(url).content
        assert frame[:4] == b"MBV2"
        meta_size, table_size, _ = struct.unpack_from("<III", frame, 4)
        start = 16 + meta_size
        table = frame[start : start + table_size]
        basis = client.get("/api/budgets/basis?floor=2023-01").content
        assert table == monori_mfk.budget_table(basis, 2024)
        assert client.get(url).content == frame
        values = [word[0] for word in struct.iter_unpack("<q", table)]
        return values[6 + 11 * 13], values[6 + 12 * 13], values[6 + 13 * 13]

    assert spending() == (0, -500, 0)
    link = f"/api/transactions/{refund}/refund"
    assert client.put(link, json={"originalId": purchase}).status_code == 200
    assert spending() == (0, -300, 0)
    path = f"/api/transactions/{purchase}"
    change = {"date": "2023-12-31T23:59:59-05:00", "amount": -600}
    assert client.patch(path, json=change).status_code == 200
    assert spending() == (-400, 0, 0)
    assert client.patch(path, json={"amount": -199}).status_code == 400
    assert spending() == (-400, 0, 0)
    assert client.delete(link).status_code == 200
    assert spending() == (-600, 0, 0)
    assert client.delete(path).status_code == 200
    assert spending() == (0, 0, 0)
