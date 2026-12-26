# Copyright (c) 2026
"""
Pin the rejection details, the cache header and the entropy widths of SSO.

The OIDC tests elsewhere compare status codes only, so every surviving mutant
of the rejection detail strings, of the response cache header, and of the
transaction and password generator widths passed unnoticed. Each guard is
driven to its rejection here and the exact detail text is pinned next to the
status code, along with the spelling of the header that forbids caching.
"""

from __future__ import annotations

import inspect
import re
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.main import app
from monori.server.app.routers import oidc
from monori.server.app.routers.oidc import _finish as flow_finish
from monori.server.app.routers.oidc import _start as flow_start
from monori.server.tests.conftest import login_as

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

PostValue = str | bytes | tuple[str, str] | dict[str, str] | list[tuple[str, str]] | bool
JwtValue = str | int | bool | None | list[str]

ISS = "https://sso.example.org/"
ROOT = "/api/auth/oidc/"
FINISH = ROOT + "finish"
LINK_START = ROOT + "link/start"
LINK_FINISH = ROOT + "link/finish"
META = {
    "authorization_endpoint": ISS + "authorize",
    "token_endpoint": ISS + "token",
    "jwks_uri": ISS + "keys",
}
CLIENT = "monori"
SECRET = "secret"
REDIRECT = "https://budget.example/oidc/callback"
ENV_VALUES = {
    "ISSUER": ISS,
    "CLIENT_ID": CLIENT,
    "CLIENT_SECRET": SECRET,
    "REDIRECT_URI": REDIRECT,
}
WIDTH_PATTERN = r"token_urlsafe\((\d+)\)"
STATE_WIDTH = 32
PASSWORD_WIDTH = 48
Transaction = dict[str, str]
Claims = dict[str, JwtValue]
Posts = list[tuple[str, dict[str, PostValue]]]


class Captured(TypedDict, total=False):
    """
    The values the stubbed provider exchange records for one flow.
    """

    id_token: str
    post_status: int
    posts: Posts
    client: TestClient


class Sso(TypedDict):
    """
    The configured provider stub for one flow.
    """

    client: TestClient
    key: RSAPrivateKey
    captured: Captured
    patch: pytest.MonkeyPatch


def _configure(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> None:
    """
    Set the provider environment, replacing any variable with an override.
    """
    for env_key, value in ENV_VALUES.items():
        monkeypatch.setenv("MONORI_OIDC_" + env_key, overrides.get(env_key, value))


def _identity(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> tuple[TestClient, RSAPrivateKey, Captured]:
    """
    Return the client with the provider endpoints and JWKS verification stubbed.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(oidc, "discover", lambda _issuer: META)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    captured: Captured = {"id_token": "", "post_status": 200, "posts": []}

    def post(url: str, **kwargs: PostValue) -> httpx.Response:
        captured["posts"].append((url, dict(kwargs)))
        return httpx.Response(
            captured["post_status"],
            request=httpx.Request("POST", url),
            json={"id_token": captured["id_token"]},
        )

    monkeypatch.setattr(oidc.httpx, "post", post)
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda *_: SimpleNamespace(key=key.public_key()),
    )
    return client, key, captured


def _start(client: TestClient, path: str = ROOT + "start") -> Transaction:
    """
    Begin a flow and return the browser-held transaction, state and nonce.

    The class is checked for real here, mirroring the sync-service tests, so the
    client import stays a runtime dependency instead of an annotation-only one.
    """
    assert isinstance(client, TestClient)
    response = client.post(path)
    assert response.status_code == 200, response.text
    body = response.json()
    query = parse_qs(urlsplit(body["url"]).query)
    return {
        "transaction": body["transaction"],
        "state": query["state"][0],
        "nonce": query["nonce"][0],
    }


def _token(start: Transaction, key: RSAPrivateKey, overrides: Claims | None = None) -> str:
    """
    Sign an identity token for the started flow with optional claim edits.
    """
    now = int(time.time())
    claims: Claims = {
        "iss": ISS,
        "aud": CLIENT,
        "sub": "person",
        "iat": now,
        "exp": now + 300,
        "nonce": start["nonce"],
        "email": "user@example.org",
        "email_verified": True,
    }
    claims.update(overrides or {})
    return jwt.encode(claims, key, algorithm="RS256")


def _finish(
    captured: Captured, start: Transaction, id_token: str, path: str = FINISH
) -> httpx.Response:
    """
    Exchange a started flow for the given identity token.
    """
    captured["id_token"] = id_token
    client = captured["client"]
    return client.post(
        path,
        json={"transaction": start["transaction"], "state": start["state"], "code": "abc"},
    )


def _detail(response: httpx.Response, status: int) -> str:
    """
    Assert the rejection status and return the detail string it reported.
    """
    assert response.status_code == status, response.text
    detail: str = response.json()["detail"]
    return detail


@pytest.fixture
def sso(anon: TestClient, monkeypatch: pytest.MonkeyPatch) -> Sso:
    """
    Configure the provider and stub discovery, the token exchange and JWKS.
    """
    client, key, captured = _identity(monkeypatch, anon)
    captured["client"] = client
    return {"client": client, "key": key, "captured": captured, "patch": monkeypatch}


def test_flow_guards_draw_the_pinned_generator_widths() -> None:
    """
    The state trio and the minted password draw the pinned number of bytes.
    """
    start_widths = {
        int(width) for width in re.findall(WIDTH_PATTERN, inspect.getsource(flow_start))
    }
    finish_widths = {
        int(width) for width in re.findall(WIDTH_PATTERN, inspect.getsource(flow_finish))
    }
    assert start_widths == {STATE_WIDTH}
    assert finish_widths == {PASSWORD_WIDTH}


def test_start_and_finish_forbid_caching_by_exact_name(sso: Sso) -> None:
    """
    A browser-held start and a minted session must carry the no-store directive.
    """
    start = _start(sso["client"])
    response = _finish(sso["captured"], start, _token(start, sso["key"]))
    assert response.status_code == 200, response.text
    names = {name.lower() for name in response.headers}
    assert "cache-control" in names
    assert response.headers["Cache-Control".lower()] == "no-store"


def test_every_missing_provider_variable_reports_the_configuration_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    An absent or empty provider variable is a 404 naming the SSO configuration.
    """
    for blank in ENV_VALUES:
        _configure(monkeypatch, **{blank: ""})
        response = anon.post(ROOT + "start")
        assert _detail(response, 404) == "SSO is not configured"
        assert anon.get(ROOT + "status").json() == {"enabled": False}


def test_malformed_provider_url_reports_the_url_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Every malformed authority shape is a 503 naming the OIDC URL.
    """
    for bad in (
        "http://sso.example.org",
        "https://user@sso.example.org",
        "https://sso.example.org:443/path#frag",
        "https:///no-host",
    ):
        _configure(monkeypatch, ISSUER=bad)
        assert _detail(anon.post(ROOT + "start"), 503) == "Invalid OIDC URL"
        assert anon.get(ROOT + "status").json() == {"enabled": False}


def test_discovery_rejects_a_foreign_issuer_by_name(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A discovery document naming another issuer is refused.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(
        oidc.httpx,
        "get",
        lambda url: httpx.Response(
            200, request=httpx.Request("GET", url), json={"issuer": "https://evil.example"}
        ),
    )
    assert _detail(anon.post(ROOT + "start"), 503) == "Unexpected OIDC issuer"


def test_discovery_transport_and_shape_failures_report_unavailable(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A transport failure or a keyless document is a 503 naming discovery.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(oidc.time, "sleep", lambda *_: None)

    def boom(url: str) -> httpx.Response:
        msg = "down"
        raise httpx.ConnectError(msg, request=httpx.Request("GET", url))

    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(oidc.httpx, "get", boom)
    assert _detail(anon.post(ROOT + "start"), 503) == "OIDC discovery unavailable"
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    monkeypatch.setattr(
        oidc.httpx,
        "get",
        lambda url: httpx.Response(200, request=httpx.Request("GET", url), json={"issuer": ISS}),
    )
    assert _detail(anon.post(ROOT + "start"), 503) == "OIDC discovery unavailable"


def test_discovery_document_with_a_plain_http_endpoint_reports_the_url_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A discovery endpoint on a plain http authority is refused as an invalid URL.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(oidc, "_discovery_cache", {})
    document = {
        "issuer": ISS,
        "authorization_endpoint": ISS + "authorize",
        "token_endpoint": "http://plain.example/token",
        "jwks_uri": ISS + "keys",
    }
    monkeypatch.setattr(
        oidc.httpx,
        "get",
        lambda url: httpx.Response(200, request=httpx.Request("GET", url), json=document),
    )
    assert _detail(anon.post(ROOT + "start"), 503) == "Invalid OIDC URL"


def test_unreadable_transaction_reports_the_verification_detail(sso: Sso) -> None:
    """
    A body the flow cannot decode at all is an SSO verification failure.
    """
    response = sso["client"].post(FINISH, json={"transaction": "x", "state": "y", "code": "z"})
    assert _detail(response, 401) == "SSO verification failed"


def test_transaction_bound_to_another_state_reports_the_transaction_detail(sso: Sso) -> None:
    """
    The browser-held state must equal the state inside the signed transaction.
    """
    start = _start(sso["client"])
    response = sso["client"].post(
        FINISH,
        json={"transaction": start["transaction"], "state": "other", "code": "abc"},
    )
    assert _detail(response, 400) == "Invalid SSO transaction"


def test_transaction_bound_to_another_client_reports_the_transaction_detail(sso: Sso) -> None:
    """
    A transaction minted for another client is rejected by the binding guard.
    """
    start = _start(sso["client"])
    forged = jwt.encode(
        {
            "aud": oidc.FLOW_AUDIENCE,
            "iss": ISS,
            "client": "some-other-client",
            "uid": None,
            "state": start["state"],
            "nonce": start["nonce"],
            "verifier": "verifier",
            "exp": int(time.time()) + 300,
        },
        oidc.auth_secret(),
        algorithm="HS256",
    )
    assert _detail(_finish(sso["captured"], {**start, "transaction": forged}, ""), 400) == (
        "Invalid SSO transaction"
    )


def test_link_transaction_used_for_plain_finish_reports_the_transaction_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    A transaction bound to a local account cannot finish an anonymous sign-in.
    """
    holder, key, captured = _identity(monkeypatch, anon)
    captured["client"] = holder
    anon.headers.update(login_as(anon, "linker@example.org"))
    start = _start(holder, LINK_START)
    assert _detail(_finish(captured, start, _token(start, key)), 400) == ("Invalid SSO transaction")


def test_token_endpoint_failure_reports_the_verification_detail(sso: Sso) -> None:
    """
    A token exchange the provider refuses is an SSO verification failure.
    """
    start = _start(sso["client"])
    sso["captured"]["post_status"] = 503
    assert _detail(_finish(sso["captured"], start, _token(start, sso["key"])), 401) == (
        "SSO verification failed"
    )


def test_unverifiable_identity_token_reports_the_verification_detail(sso: Sso) -> None:
    """
    An identity token that is not a verifiable JWT is a verification failure.
    """
    start = _start(sso["client"])
    assert _detail(_finish(sso["captured"], start, "not-a-jwt"), 401) == ("SSO verification failed")


@pytest.mark.parametrize(
    ("field", "value", "status", "detail"),
    [
        ("nonce", "a-different-nonce", 401, "Invalid identity token"),
        ("azp", "some-other-client", 401, "Invalid identity token"),
        ("sub", "", 401, "Invalid identity token"),
        ("sub", None, 401, "SSO verification failed"),
        ("email_verified", False, 409, "Sign in with a password and link SSO in Settings"),
        ("email_verified", None, 409, "Sign in with a password and link SSO in Settings"),
        ("email", None, 409, "Sign in with a password and link SSO in Settings"),
    ],
)
def test_identity_claim_guards_report_their_own_detail(
    sso: Sso, field: str, value: JwtValue, status: int, detail: str
) -> None:
    """
    Each identity claim guard rejects with a detail naming its own failure.
    """
    start = _start(sso["client"])
    response = _finish(sso["captured"], start, _token(start, sso["key"], {field: value}))
    assert _detail(response, status) == detail


def test_multi_audience_identity_token_without_azp_is_refused(sso: Sso) -> None:
    """
    A multi-audience identity token that does not name us is not ours.
    """
    start = _start(sso["client"])
    signed = _token(start, sso["key"], {"aud": [CLIENT, "another"]})
    assert _detail(_finish(sso["captured"], start, signed), 401) == "Invalid identity token"


def test_multi_audience_identity_token_naming_us_is_admitted(sso: Sso) -> None:
    """
    A multi-audience identity token that names us as azp is admitted.
    """
    start = _start(sso["client"])
    signed = _token(start, sso["key"], {"aud": ["other", CLIENT], "azp": CLIENT})
    assert _finish(sso["captured"], start, signed).status_code == 200


def test_unadmitted_identity_reports_the_admission_detail(sso: Sso) -> None:
    """
    An identity outside the allowlist is refused admission by name.
    """
    sso["patch"].setenv("MONORI_SSO_ONLY_USER_IDS", "999")
    start = _start(sso["client"])
    assert _detail(_finish(sso["captured"], start, _token(start, sso["key"])), 403) == (
        "This identity is not admitted to Monori"
    )


def test_link_start_under_the_allowlist_reports_the_linking_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Linking while the allowlist is active is refused with its own detail.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(oidc, "discover", lambda _issuer: META)
    local_user = AuthenticatedUser(
        id=7,
        email="local@example.org",
        created_at="2026-01-01T00:00:00",
        is_admin=False,
        last_login=None,
        base_currency="RUB",
        default_account_id=None,
    )
    app.dependency_overrides[current_user] = lambda: local_user
    try:
        monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "7")
        assert anon.get(ROOT + "status").json() == {"enabled": True, "ssoOnly": True}
        assert _detail(anon.post(ROOT + "link/start"), 403) == "Identity linking is disabled"
    finally:
        app.dependency_overrides.pop(current_user, None)


def test_link_finish_bound_to_another_user_reports_the_conflict_detail(
    anon: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    An identity already linked elsewhere cannot bind to a second account.
    """
    holder, key, captured = _identity(monkeypatch, anon)
    captured["client"] = holder
    start = _start(holder)
    _finish(captured, start, _token(start, key, {"sub": "already-bound"}))
    anon.headers.update(login_as(anon, "second@example.org"))
    other = _start(holder, LINK_START)
    again = _token(other, key, {"sub": "already-bound"})
    conflict = _finish(captured, other, again, LINK_FINISH)
    assert _detail(conflict, 409) == "SSO identity already linked"
