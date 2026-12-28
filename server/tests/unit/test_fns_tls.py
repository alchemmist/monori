# Copyright (c) 2026
"""Keep the FNS intermediate scoped and require a complete, verified chain."""

import hashlib
import os
import ssl
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from monori.server.app.connectors import fns_tls


def test_fns_intermediate_does_not_replace_root_validation() -> None:
    context = fns_tls.api_tls()
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert not context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    assert "b59410f367b986e98e53a9789a6580553a74be515211d9f6ecb6e8a11e83aeaa" in {
        hashlib.sha256(cert).hexdigest() for cert in context.get_ca_certs(binary_form=True)
    }


def test_api_tls_clears_only_partial_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_flags = ssl.VERIFY_X509_STRICT | ssl.VERIFY_X509_PARTIAL_CHAIN
    monkeypatch.setattr(httpx, "create_ssl_context", lambda: context)

    assert fns_tls.api_tls().verify_flags == ssl.VERIFY_X509_STRICT


def test_api_client_uses_fns_tls_and_request_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    origin = "https://portal.example"
    api = "https://api.example/v1/"
    context = fns_tls.api_tls()
    monkeypatch.setattr(fns_tls, "api_tls", lambda: context)
    client = Mock()
    monkeypatch.setattr(httpx, "Client", client)

    assert fns_tls.api_client(origin, api, "test-agent") is client.return_value
    client.assert_called_once_with(
        base_url=api,
        verify=context,
        headers={
            "Origin": origin,
            "Referer": "https://portal.example/",
            "User-Agent": "test-agent",
        },
        timeout=30,
    )


def test_browser_uses_disposable_nss_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed = tmp_path / "cert9.db"
    monkeypatch.setattr(fns_tls, "_NSS", seed)
    with fns_tls.browser_environment() as env:
        assert env is None
    seed.write_bytes(b"issuer cache")
    with fns_tls.browser_environment() as env:
        assert env is not None
        assert env["HOME"] != os.environ.get("HOME")
        assert isinstance(env["XDG_DATA_HOME"], str)
        db = Path(env["XDG_DATA_HOME"]) / "pki/nssdb/cert9.db"
        assert db.read_bytes() == seed.read_bytes()
        db.write_bytes(b"modified")
    assert not db.exists()
    assert seed.read_bytes() == b"issuer cache"
