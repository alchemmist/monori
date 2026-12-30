# Copyright (c) 2026
"""Prestable may only read links for the existing production SSO population."""

import pytest
from fastapi import HTTPException

from monori.server.app.routers import oidc

STAGE = "https://auth.socrat.alchemmist.xyz/application/o/monori-prestable/"
PRODUCTION = "https://auth.socrat.alchemmist.xyz/application/o/monori/"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MONORI_SSO_ONLY_USER_IDS", ""),
        ("MONORI_SSO_ONLY_USER_IDS", "1,missing"),
        ("MONORI_CONNECTIONS_READ_ONLY", "0"),
        ("MONORI_OIDC_CLIENT_ID", "socrat-monori"),
        ("MONORI_OIDC_REDIRECT_URI", "https://monori.alchemmist.xyz/oidc/callback"),
    ],
)
def test_only_dedicated_stage_can_resolve_production_links(
    monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    """Reject link attempts, missing restrictions and production client reuse."""
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1,2")
    monkeypatch.setenv("MONORI_CONNECTIONS_READ_ONLY", "1")
    monkeypatch.setenv("MONORI_OIDC_CLIENT_ID", "socrat-monori-prestable")
    monkeypatch.setenv(
        "MONORI_OIDC_REDIRECT_URI", "https://prestable.monori.alchemmist.xyz/oidc/callback"
    )
    assert oidc.identity_namespace(STAGE, None) == PRODUCTION
    with pytest.raises(HTTPException) as linking:
        oidc.identity_namespace(STAGE, 1)
    assert linking.value.status_code == 403
    monkeypatch.setenv(key, value)
    with pytest.raises(HTTPException) as denied:
        oidc.identity_namespace(STAGE, None)
    assert denied.value.status_code == 403
    assert oidc.identity_namespace(PRODUCTION, None) == PRODUCTION
    assert oidc.identity_namespace(STAGE + "other", None) == STAGE + "other"
