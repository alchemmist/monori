# Copyright (c) 2026
"""Second-side OIDC survivors: retry on a stalled discovery endpoint, vanishing user."""

import json
import os
import socket
import threading
import time

import sys
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

import monori.server.app.db as dbmod
from monori.server.app.routers import oidc

sys.path.insert(0, str(Path(__file__).parent))
from test_oidc_flow_mutation import CLIENT, ISS, ROOT, _configure  # noqa: E402


def test_discovery_retries_once_when_the_endpoint_stalls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    served = threading.Event()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"

        def stall_first() -> None:
            with listener.accept()[0] as first:
                served.set()
                responder.start()
                time.sleep(8)  # longer than httpx's 5s read timeout

        responder_done = threading.Event()

        def serve_second() -> None:
            with listener.accept()[0] as second:
                second.recv(65536)
                body = json.dumps({"token_endpoint": url + "/token"}).encode()
                second.sendall(
                    b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                    b"Content-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
            responder_done.set()

        responder = threading.Thread(target=serve_second, daemon=True)
        staller = threading.Thread(target=stall_first, daemon=True)
        staller.start()
        served.wait(5)

        response = oidc._discovery_document(url + "/.well-known/openid-configuration")
        assert response.status_code == 200
        assert response.json()["token_endpoint"] == url + "/token"
        assert responder_done.wait(10)
        staller.join(10)


@pytest.mark.skipif("MONORI_TEST_CLUSTER" in os.environ, reason="SQLite trigger only")
def test_sso_finish_survives_a_new_user_vanishing_mid_link(
    anon: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    start = anon.post(ROOT + "start").json()
    from urllib.parse import parse_qs, urlsplit

    query = parse_qs(urlsplit(start["url"]).query)
    claims = {
        "iss": ISS,
        "aud": CLIENT,
        "sub": "ghost-person",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "nonce": query["nonce"][0],
        "email": "ghost@example.org",
        "email_verified": True,
    }

    from types import SimpleNamespace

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

    db = dbmod.connect(dbmod.DB_PATH)
    db.execute(
        """
        CREATE TRIGGER erase_sso_user AFTER INSERT ON oidc_identities
        BEGIN
            DELETE FROM oidc_identities WHERE issuer = new.issuer AND subject = new.subject;
            DELETE FROM accounts WHERE user_id = new.user_id;
            DELETE FROM users WHERE id = new.user_id;
        END
        """
    )
    db.commit()
    db.close()

    with pytest.raises(RuntimeError, match="identity user was not found"):
        anon.post(
            ROOT + "finish",
            json={"transaction": start["transaction"], "state": query["state"][0], "code": "abc"},
        )
