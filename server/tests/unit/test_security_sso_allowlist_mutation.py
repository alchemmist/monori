# Copyright (c) 2026
"""Pin the comma-splitting in the SSO allowlist used by access-token decode."""

from datetime import UTC, datetime

import jwt
import pytest

from monori.server.app import security


def _signed_token(user_id: int, *, oidc: bool) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + security.TOKEN_TTL,
        "oidc": oidc,
    }
    return jwt.encode(claims, security.auth_secret(), algorithm=security.ALGORITHM)


def test_sso_allowlist_splits_on_comma_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1, 2")

    assert security.sso_only_users() == frozenset({"1", "2"})


def test_multi_user_allowlist_admits_each_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1, 2")

    admitted = security.decode_access_token(_signed_token(1, oidc=True))
    assert admitted.sub == "1"
    assert admitted.oidc is True


def test_multi_user_allowlist_admits_second_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1, 2")

    admitted = security.decode_access_token(_signed_token(2, oidc=True))
    assert admitted.sub == "2"


def test_multi_user_allowlist_rejects_unlisted_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1, 2")

    with pytest.raises(jwt.InvalidTokenError):
        security.decode_access_token(_signed_token(3, oidc=True))


def test_multi_user_allowlist_rejects_password_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "1, 2")

    with pytest.raises(jwt.InvalidTokenError):
        security.decode_access_token(_signed_token(1, oidc=False))
