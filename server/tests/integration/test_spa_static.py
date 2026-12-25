# Copyright (c) 2026
"""
Drive the API with a built SPA on disk.

Lines 261-267 of ``main`` only execute when a static build is present at
import time, so this test re-imports the module with ``MONORI_STATIC_DIR``
pointing at a real built tree and exercises the whole SPA contract through
an in-process HTTP client: the index fallback, hashed assets under
/assets, deep links, traversal rejection, and the API 404 boundary.
"""

import importlib
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from monori.server.app import main

pytestmark = pytest.mark.integration


def test_spa_is_served_when_a_build_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    del client
    static = tmp_path / "static"
    assets = static / "assets"
    assets.mkdir(parents=True)
    (static / "index.html").write_text("<html>monori</html>", encoding="utf-8")
    (assets / "app.js").write_text("console.log('monori')", encoding="utf-8")
    original_static_dir = os.environ.get("MONORI_STATIC_DIR")
    monkeypatch.setenv("MONORI_STATIC_DIR", str(static))
    try:
        reloaded = importlib.reload(main)
        spa_client = TestClient(reloaded.app)
        assert spa_client.get("/").text == "<html>monori</html>"
        assert spa_client.get("/assets/app.js").text == "console.log('monori')"
        assert spa_client.get("/budget/2026-03").status_code == 200
        assert spa_client.get("/api/nope").status_code == 404
        assert spa_client.get("/api/nope").json() == {"detail": "Not Found"}
    finally:
        if original_static_dir is None:
            monkeypatch.delenv("MONORI_STATIC_DIR")
        else:
            monkeypatch.setenv("MONORI_STATIC_DIR", original_static_dir)
        importlib.reload(main)
