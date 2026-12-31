# Copyright (c) 2026
"""
Private first-run progress, independent of financial writes.
"""

import pytest
from fastapi.testclient import TestClient

from monori.server.tests.conftest import login_as

pytestmark = pytest.mark.integration
URL = "/api/onboarding?owner_id=1"
START = {"revision": 0, "step": 0, "completed": False, "skipped": False}


def test_progress_is_opt_in(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    for value in (None, "0", "true"):
        if value is None:
            monkeypatch.delenv("MONORI_ONBOARDING", raising=False)
        else:
            monkeypatch.setenv("MONORI_ONBOARDING", value)
        for response in (client.get(URL), client.put(URL, json=START)):
            assert response.status_code == 409
            assert response.json() == {"detail": "onboarding is disabled"}
    monkeypatch.setenv("MONORI_ONBOARDING", "1")
    assert client.get(URL).json() == START


def test_progress_owner(anon: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ONBOARDING", "1")
    assert anon.get(URL).status_code == 401
    assert anon.put(URL, json=START).status_code == 401
    first = login_as(anon, "first@example.com")
    second = login_as(anon, "second@example.com")
    assert anon.put(URL, headers=first, json={**START, "step": 3}).status_code == 200
    refused = anon.get(URL, headers=second)
    assert refused.status_code == 403
    assert refused.json() == {"detail": "Account changed. Reload onboarding."}
    assert anon.put(URL, headers=second, json=START).status_code == 403
    other = "/api/onboarding?owner_id=2"
    assert anon.get(other, headers=second).json() == START
    assert anon.put(other, headers=second, json=START).status_code == 200
    assert anon.get(URL, headers=first).json() == {**START, "step": 3, "revision": 1}


def test_progress_resume_and_revisit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ONBOARDING", "1")
    initial = client.get(URL)
    assert initial.headers["cache-control"] == "no-store"
    assert initial.json() == START
    snapshot = client.get("/api/snapshot").json()
    for revision, step in enumerate((0, 2, 1, 5, 6, 0)):
        body = {
            "revision": revision,
            "step": step,
            "completed": step == 6,
            "skipped": revision == 0,
        }
        expected = {**body, "revision": revision + 1}
        assert client.put(URL, json=body).json() == expected
        stale = client.put(URL, json={**START, "revision": revision})
        assert stale.status_code == 409
        assert stale.json() == {"detail": "Onboarding changed. Reload progress."}
        result = client.get(URL)
        assert result.headers["cache-control"] == "no-store"
        assert result.json() == expected
    assert client.get("/api/snapshot").json() == snapshot


def test_invalid_progress(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_ONBOARDING", "1")
    for invalid in (
        {"revision": -1},
        {"revision": 2**53},
        {"revision": "0"},
        {"step": -1},
        {"step": 7, "completed": True},
        {"step": True},
        {"step": 6},
        {"completed": True},
        {"step": 6, "completed": True, "skipped": True},
        {"skipped": 0},
        {"completed": "false"},
        {"data": {"account": "private"}},
    ):
        assert client.put(URL, json={**START, **invalid}).status_code == 422
    assert client.get(URL).json() == START
