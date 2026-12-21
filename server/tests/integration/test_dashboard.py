# Copyright (c) 2026
"""Dashboard storage and ownership boundaries."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from monori.server.app.deps import conn
from monori.server.app.routers.dashboard import MAX_REVISION
from monori.server.tests.conftest import login_as

pytestmark = pytest.mark.integration
URL = "/api/dashboard/layout?owner_id=1"
CARD = {"i": "year:income", "x": 7.5, "y": 2.5, "w": 7.5, "h": 3.75}


def test_dashboard_layout(client: TestClient) -> None:
    """Reject stale first writes and stale edits, and preserve fractional geometry."""
    assert client.get(URL).json() == {"revision": 0, "items": []}
    first = {"revision": 0, "items": [CARD]}
    saved = client.put(URL, json=first)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {**first, "revision": 1}
    assert client.put(URL, json={"revision": 0, "items": []}).status_code == 409
    assert client.get(URL).json() == saved.json()
    second = {"revision": 1, "items": []}
    assert client.put(URL, json=second).json() == {"revision": 2, "items": []}
    assert client.put(URL, json=saved.json()).status_code == 409
    assert client.get(URL).json() == {"revision": 2, "items": []}


def test_dashboard_owner(anon: TestClient) -> None:
    """A login in another tab cannot read or overwrite another user's layout."""
    body = {"revision": 0, "items": [CARD]}
    assert anon.get(URL).status_code == 401
    assert anon.put(URL, json=body).status_code == 401
    first = login_as(anon, "first@example.com")
    second = login_as(anon, "second@example.com")
    assert anon.put(URL, json=body, headers=first).status_code == 200
    assert anon.get(URL, headers=second).status_code == 403
    assert anon.put(URL, json=body, headers=second).status_code == 403
    other = "/api/dashboard/layout?owner_id=2"
    assert anon.get(other, headers=second).json() == {"revision": 0, "items": []}
    assert anon.put(other, json=body, headers=second).status_code == 200


@pytest.mark.parametrize(
    "items",
    [
        [CARD, CARD],
        [{**CARD, "x": 41}],
        [{**CARD, "h": 0}],
        [{**CARD, "x": 0.25}],
        [{**CARD, "w": 1.25}],
        [{**CARD, "html": "unexpected"}],
    ],
)
def test_invalid_dashboard(client: TestClient, items: list[dict[str, str | float]]) -> None:
    """Only unique, bounded geometry is accepted."""
    assert client.put(URL, json={"revision": 0, "items": items}).status_code == 422


def test_revision_boundary(client: TestClient) -> None:
    """Cross the signed integer boundary and reject exhaustion before writing."""
    with closing(conn()) as db:
        db.execute(
            "INSERT INTO dashboard_layouts(user_id, revision, document) VALUES (1, ?, '[]')",
            (2**31 - 2,),
        )
        db.commit()
    for revision in (2**31 - 2, 2**31 - 1):
        saved = client.put(URL, json={"revision": revision, "items": []})
        assert saved.json() == {"revision": revision + 1, "items": []}
    with closing(conn()) as db:
        db.execute("UPDATE dashboard_layouts SET revision = ?", (MAX_REVISION,))
        db.commit()
    assert client.put(URL, json={"revision": MAX_REVISION, "items": [CARD]}).status_code == 409
    assert client.get(URL).json() == {"revision": MAX_REVISION, "items": []}
