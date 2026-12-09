# Copyright (c) 2026
"""
Pin OIDC discovery retry, cache, normalisation and https-guard edges.

These tests target surviving mutants in the SSO discovery and URL-hardening
helpers: which gateway statuses trigger the single retry, the retry backoff
window, the discovery cache lifetime, trailing-slash normalisation of the
well-known URL, and every malformed-authority shape.
"""

from collections.abc import Callable

import httpx
import pytest

from monori.server.app.routers import oidc

ISS = "https://gw.example"
_GET = "GET"


def _body(issuer: str) -> dict[str, str]:
    """Return a discovery document derived only from the issuer."""
    return {
        "issuer": issuer,
        "authorization_endpoint": issuer + "/authorize",
        "token_endpoint": issuer + "/token",
        "jwks_uri": issuer + "/keys",
    }


def test_https_guard_rejects_every_malformed_authority_variant() -> None:
    """Each malformed authority shape must raise the discovery 503."""
    for bad in (
        "http://sso.example.org",
        "https://user@sso.example.org",
        "https://sso.example.org:443/path?x=1#frag",
        "https://sso.example.org#frag",
        "https:///no-host",
    ):
        with pytest.raises(oidc.HTTPException) as failure:
            getattr(oidc, "_https", None)(bad)
        assert failure.value.status_code == 503


def _fake_get(
    seen: list[int],
    codes: list[int],
    issuer: str,
) -> Callable[[str], httpx.Response]:
    """Return a stub GET that replays codes then recovers with 200."""

    def fetch(url: str) -> httpx.Response:
        code = codes[len(seen)] if len(seen) < len(codes) else 200
        seen.append(code)
        return httpx.Response(
            code,
            json=_body(issuer),
            request=httpx.Request("GET", url),
        )

    return fetch


def test_discovery_retries_each_gateway_status_then_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """502 and 504 are transient and must be retried once before success."""
    monkeypatch.setattr(oidc.time, "sleep", lambda *_a: None)
    for status in (502, 504):
        monkeypatch.setattr(oidc, "_discovery_cache", {})
        seen: list[int] = []
        monkeypatch.setattr(oidc.httpx, "get", _fake_get(seen, [status], ISS))
        result = oidc.discover(ISS)
        assert seen == [status, 200]
        assert result["token_endpoint"] == ISS + "/token"


def test_discovery_rejects_non_gateway_error_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-gateway errors must fail fast without consuming the single retry."""
    monkeypatch.setattr(oidc.time, "sleep", lambda *_a: None)
    for status in (400, 500):
        monkeypatch.setattr(oidc, "_discovery_cache", {})
        seen: list[int] = []
        monkeypatch.setattr(oidc.httpx, "get", _fake_get(seen, [status], ISS))
        with pytest.raises(oidc.HTTPException) as failure:
            oidc.discover(ISS)
        assert failure.value.status_code == 503
        assert seen == [status]


def test_discovery_backs_off_once_before_the_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry waits the configured backoff, not a missing or ten-fold delay."""
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    sleeps: list[float] = []
    monkeypatch.setattr(oidc.time, "sleep", sleeps.append)

    def fetch(url: str) -> httpx.Response:
        code = 503 if len(sleeps) < 1 else 200
        return httpx.Response(code, json=_body(ISS), request=httpx.Request(_GET, url))

    monkeypatch.setattr(oidc.httpx, "get", fetch)
    result = oidc.discover(ISS)
    assert sleeps == [pytest.approx(0.25)]
    assert result["token_endpoint"] == ISS + "/token"


def test_discovery_fetches_once_then_caches_and_refetches_after_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fresh metadata is reused until DISCOVERY_TTL_SECONDS, then refetched."""
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    calls: list[str] = []
    clock = [1000.0]

    def fetch(url: str) -> httpx.Response:
        calls.append(url)
        return httpx.Response(200, json=_body(ISS), request=httpx.Request(_GET, url))

    monkeypatch.setattr(oidc.httpx, "get", fetch)
    monkeypatch.setattr(oidc, "monotonic", lambda: clock[0])
    assert oidc.discover(ISS)["jwks_uri"] == ISS + "/keys"
    assert len(calls) == 1
    assert oidc.discover(ISS)["token_endpoint"] == ISS + "/token"
    assert len(calls) == 1
    clock[0] += oidc.DISCOVERY_TTL_SECONDS - 1
    assert oidc.discover(ISS)["token_endpoint"] == ISS + "/token"
    assert len(calls) == 1
    clock[0] += 1
    assert oidc.discover(ISS)["token_endpoint"] == ISS + "/token"
    assert len(calls) == 2


def test_discovery_normalises_trailing_slash_before_the_wellknown_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Collapse a trailing issuer slash so the well-known path joins exactly once."""
    issuer = "https://slash.example/"
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    urls: list[str] = []

    def fetch(url: str) -> httpx.Response:
        urls.append(url)
        return httpx.Response(200, json=_body(issuer), request=httpx.Request(_GET, url))

    monkeypatch.setattr(oidc.httpx, "get", fetch)
    result = oidc.discover(issuer)
    expected = "https://slash.example/.well-known/openid-configuration"
    assert urls == [expected]
    assert result["token_endpoint"].endswith("/token")
