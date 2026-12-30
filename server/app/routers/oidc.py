# Copyright (c) 2026
"""Confidential OIDC authorization code flow for one configured provider."""

import base64
import hashlib
import os
import secrets
import time
from contextlib import closing
from time import monotonic
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field
from pydantic.dataclasses import dataclass

from monori.common import JsonValue
from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db import DatabaseConnection, begin_write
from monori.server.app.db_records import row_int, row_str
from monori.server.app.deps import conn
from monori.server.app.routers.auth_router import (
    OAuthTokenType,
    TokenResponse,
    create_user,
    record_login,
)
from monori.server.app.security import auth_secret, create_access_token, sso_only_users

router = APIRouter(prefix="/api/auth/oidc", tags=["auth"])
User = Annotated[AuthenticatedUser, Depends(current_user)]
FLOW_AUDIENCE = "monori-oidc-transaction"


@dataclass
class Finish:
    """Browser-held transaction and provider response."""

    transaction: str = Field(max_length=8192)
    code: str = Field(min_length=1, max_length=8192)
    state: str = Field(min_length=1, max_length=256)


def _config() -> tuple[str, str, str, str]:
    issuer, client, secret, redirect = (
        os.getenv("MONORI_OIDC_" + key, "")
        for key in ("ISSUER", "CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI")
    )
    if not all((issuer, client, secret, redirect)):
        raise HTTPException(404, "SSO is not configured")
    return _https(issuer), client, secret, _https(redirect)


def _https(value: str) -> str:
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
        raise HTTPException(503, "Invalid OIDC URL")
    return value


DISCOVERY_TTL_SECONDS = 300
_discovery_cache: dict[str, tuple[float, dict[str, str]]] = {}


def _discovery_document(url: str) -> httpx.Response:
    try:
        response = httpx.get(url)
    except httpx.TimeoutException:
        pass
    else:
        if response.status_code not in (502, 503, 504):
            response.raise_for_status()
            return response
    time.sleep(0.25)
    response = httpx.get(url)
    response.raise_for_status()
    return response


def discover(issuer: str) -> dict[str, str]:
    """Reuse validated metadata for the same issuer during short provider interruptions."""
    cached = _discovery_cache.get(issuer)
    if cached is not None and monotonic() < cached[0]:
        return cached[1]
    try:
        response = _discovery_document(issuer.rstrip("/") + "/.well-known/openid-configuration")
        data = response.json()
        if data["issuer"] == issuer:
            endpoints = {
                k: _https(data[k]) for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")
            }
            _discovery_cache[issuer] = (monotonic() + DISCOVERY_TTL_SECONDS, endpoints)
            return endpoints
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(503, "OIDC discovery unavailable") from exc
    raise HTTPException(503, "Unexpected OIDC issuer")


@router.get("/status")
def status() -> dict[str, bool]:
    """Advertise SSO only when the confidential client is configured."""
    policy = {"ssoOnly": True} if sso_only_users() is not None else {}
    try:
        _config()
    except HTTPException:
        return {"enabled": False, **policy}
    return {"enabled": True, **policy}


def _start(response: Response, uid: int | None) -> dict[str, str]:
    issuer, client, _, redirect = _config()
    meta = discover(issuer)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    transaction = jwt.encode(
        {
            "aud": FLOW_AUDIENCE,
            "iss": issuer,
            "client": client,
            "uid": uid,
            "state": state,
            "nonce": nonce,
            "verifier": verifier,
            "exp": int(time.time()) + 300,
        },
        auth_secret(),
        algorithm="HS256",
    )
    query = urlencode(
        {
            "client_id": client,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": "openid profile email",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    response.headers["Cache-Control"] = "no-store"
    return {"url": meta["authorization_endpoint"] + "?" + query, "transaction": transaction}


@router.post("/start")
def start(response: Response) -> dict[str, str]:
    """Begin a sign-in."""
    return _start(response, None)


@router.post("/link/start")
def link_start(response: Response, user: User) -> dict[str, str]:
    """Bind an explicit linking request to the current local user."""
    if sso_only_users() is not None:
        raise HTTPException(403, "Identity linking is disabled")
    return _start(response, user.id)


def _verify_identity(body: Finish, uid: int | None) -> tuple[str, str, str | None]:
    issuer, client, secret, redirect = _config()
    try:
        flow = jwt.decode(
            body.transaction,
            auth_secret(),
            algorithms=["HS256"],
            audience=FLOW_AUDIENCE,
            issuer=issuer,
            options={"require": ["exp", "aud", "iss"]},
        )
        if flow["client"] != client or flow["uid"] != uid or flow["state"] != body.state:
            raise HTTPException(400, "Invalid SSO transaction")
        meta = discover(issuer)
        token = httpx.post(
            meta["token_endpoint"],
            auth=(client, secret),
            data={
                "grant_type": "authorization_code",
                "code": body.code,
                "code_verifier": flow["verifier"],
                "redirect_uri": redirect,
            },
        )
        token.raise_for_status()
        raw = token.json()["id_token"]
        key = jwt.PyJWKClient(meta["jwks_uri"], timeout=5).get_signing_key_from_jwt(raw)
        claims = jwt.decode(
            raw,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=client,
            options={"require": ["sub", "iss", "aud", "exp", "iat", "nonce"]},
        )
        _validate_identity(claims, flow["nonce"], client)
        email = claims.get("email")
        verified = (
            email if claims.get("email_verified") is True and isinstance(email, str) else None
        )
        return issuer, claims["sub"], verified
    except (jwt.PyJWTError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(401, "SSO verification failed") from exc


def _validate_identity(claims: dict[str, JsonValue], nonce: JsonValue, client: str) -> None:
    if (
        claims["nonce"] != nonce
        or claims.get("azp", client) != client
        or (isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and "azp" not in claims)
        or not isinstance(claims["sub"], str)
        or not claims["sub"]
    ):
        raise HTTPException(401, "Invalid identity token")


def identity_namespace(issuer: str, uid: int | None) -> str:
    """Resolve existing links only after full provider-specific token verification."""
    stage = "https://auth.socrat.alchemmist.xyz/application/o/monori-prestable/"
    if issuer != stage:
        return issuer
    allowed = sso_only_users()
    if (
        uid is not None
        or not allowed
        or not all(item.isdecimal() for item in allowed)
        or os.getenv("MONORI_CONNECTIONS_READ_ONLY") != "1"
        or os.getenv("MONORI_OIDC_CLIENT_ID") != "socrat-monori-prestable"
        or os.getenv("MONORI_OIDC_REDIRECT_URI")
        != "https://prestable.monori.alchemmist.xyz/oidc/callback"
    ):
        raise HTTPException(403, "Invalid Prestable identity boundary")
    return "https://auth.socrat.alchemmist.xyz/application/o/monori/"


def _linked_user(
    c: DatabaseConnection, identity: tuple[str, str], uid: int | None, verified: str | None
) -> int:
    row = c.execute(
        "SELECT user_id FROM oidc_identities WHERE issuer=? AND subject=?", identity
    ).fetchone()
    allowed = sso_only_users()
    if allowed is not None and (
        uid is not None or row is None or str(row_int(row, "user_id")) not in allowed
    ):
        raise HTTPException(403, "This identity is not admitted to Monori")
    if row is not None:
        existing_user_id = row_int(row, "user_id")
        if uid is not None and uid != existing_user_id:
            raise HTTPException(409, "SSO identity already linked")
        user_id = existing_user_id
    else:
        if uid is None:
            if verified is None:
                raise HTTPException(409, "Sign in with a password and link SSO in Settings")
            user_id = create_user(c, verified, secrets.token_urlsafe(48), commit=False).id
        else:
            user_id = uid
        c.execute(
            "INSERT INTO oidc_identities (issuer, subject, user_id) VALUES (?, ?, ?)",
            (*identity, user_id),
        )
    return user_id


def _finish(body: Finish, response: Response, uid: int | None) -> TokenResponse:
    issuer, subject, verified = _verify_identity(body, uid)
    issuer = identity_namespace(issuer, uid)
    with closing(conn()) as c, c:
        begin_write(c)
        user_id = _linked_user(c, (issuer, subject), uid, verified)
        user_row = c.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
        if user_row is None:
            msg = "identity user was not found"
            raise RuntimeError(msg)
        email = row_str(user_row, "email")
        record_login(c, user_id, email)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=create_access_token(user_id, oidc=True), token_type=OAuthTokenType.BEARER
    )


@router.post("/finish")
def finish(body: Finish, response: Response) -> TokenResponse:
    """Exchange a browser-bound authorization response for a Monori session."""
    return _finish(body, response, None)


@router.post("/link/finish")
def link_finish(body: Finish, response: Response, user: User) -> TokenResponse:
    """Require the initiating local account to still be signed in."""
    return _finish(body, response, user.id)
