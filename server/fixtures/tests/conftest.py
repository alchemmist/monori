# Copyright (c) 2026
"""Local-only credentials for tests run inside the disposable pgtests harness."""

import secrets

import pytest


@pytest.fixture
def password(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("MONORI_FIXTURE_TARGET", "private-pgtests")
    monkeypatch.setenv("MONORI_AUTH_SECRET", secrets.token_hex(32))
    return secrets.token_urlsafe(24)
