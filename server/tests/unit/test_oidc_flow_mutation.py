# Copyright (c) 2026
"""
Pin the OIDC session-lifetime and identity-provisioning atomicity contracts.

The signed authorization transaction is short lived, and the account minted for
a brand new SSO identity is only durable once the identity row that binds it to
the provider subject exists, so a failure between the two writes cannot leave a
password-less orphan behind.
"""

import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from monori.server.app.db import DatabaseConnection
from monori.server.app.deps import UserResponse
from monori.server.app.routers import auth_router, oidc

ISS = "https://id.example/application/o/monori/"
ROOT = "/api/auth/oidc/"
CLIENT = "monori"
TRANSACTION_TTL_SECONDS = 300


class _ProvisioningInterruptedError(RuntimeError):
    """Abort the SSO finish right after the local account row is created."""


def _configure(monkeypatch: pytest.MonkeyPatch) -> None:
    for env_key, value in {
        "ISSUER": ISS,
        "CLIENT_ID": CLIENT,
        "CLIENT_SECRET": "secret",
        "REDIRECT_URI": "https://budget.example/oidc/callback",
    }.items():
        monkeypatch.setenv("MONORI_OIDC_" + env_key, value)
    monkeypatch.setattr(
        oidc,
        "discover",
        lambda *_: {
            "authorization_endpoint": ISS + "authorize",
            "token_endpoint": ISS + "token",
            "jwks_uri": ISS + "keys",
        },
    )


def test_authorization_transaction_expires_after_five_minutes(
    anon: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    transaction = anon.post(ROOT + "start").json()["transaction"]
    issued_before = int(time.time())
    claims = jwt.decode(
        transaction,
        oidc.auth_secret(),
        algorithms=["HS256"],
        audience=oidc.FLOW_AUDIENCE,
        issuer=ISS,
    )
    issued_after = int(time.time())
    assert claims["exp"] - issued_after <= TRANSACTION_TTL_SECONDS
    assert claims["exp"] - issued_before >= TRANSACTION_TTL_SECONDS


def test_new_sso_identity_is_committed_atomically_with_its_identity_row(
    anon: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {
        "iss": ISS,
        "aud": CLIENT,
        "sub": "fresh-person",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "email": "fresh@example.org",
        "email_verified": True,
    }
    monkeypatch.setattr(
        jwt.PyJWKClient,
        "get_signing_key_from_jwt",
        lambda *_: SimpleNamespace(key=key.public_key()),
    )
    monkeypatch.setattr(
        oidc.httpx,
        "post",
        lambda *_args, **_kwargs: httpx.Response(
            200,
            request=httpx.Request("POST", ISS + "token"),
            json={"id_token": jwt.encode(claims, key, algorithm="RS256")},
        ),
    )

    real_create_user = auth_router.create_user

    def interrupt(c: DatabaseConnection, email: str, password: str, **kwargs: bool) -> UserResponse:
        created = real_create_user(c, email, password, **kwargs)
        if kwargs.get("commit") is False:
            raise _ProvisioningInterruptedError
        return created

    monkeypatch.setattr(oidc, "create_user", interrupt)

    start = anon.post(ROOT + "start").json()
    query = parse_qs(urlsplit(start["url"]).query)
    claims["nonce"] = query["nonce"][0]

    with pytest.raises(_ProvisioningInterruptedError):
        anon.post(
            ROOT + "finish",
            json={
                "transaction": start["transaction"],
                "state": query["state"][0],
                "code": "abc",
            },
        )

    monkeypatch.setattr(oidc, "create_user", real_create_user)
    assert (
        anon.post(
            "/api/auth/token",
            data={"username": "fresh@example.org", "password": "hunter2pw"},
        ).status_code
        == 401
    )
