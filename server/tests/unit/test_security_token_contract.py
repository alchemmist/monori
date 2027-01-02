# Copyright (c) 2026
"""
Pin the access-token lifetime claims and the secret-file race resolution.

The seven-day TTL is the session contract: exp must sit exactly one TTL after
iat, an expired token must be refused, and a concurrent secret creator that
loses the exclusive-create race must read back the winner's secret instead of
its own.
"""

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest

import monori.server.app.db as dbmod
from monori.server.app import security


@pytest.fixture(autouse=True)
def _secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_AUTH_SECRET", "x" * 40)
    monkeypatch.delenv("MONORI_SSO_ONLY_USER_IDS", raising=False)


def test_token_lifetime_is_exactly_the_configured_ttl() -> None:
    before = int(datetime.now(UTC).timestamp())
    payload = security.decode_access_token(security.create_access_token(1))
    after = int(datetime.now(UTC).timestamp())
    assert payload.exp - payload.iat == int(security.TOKEN_TTL.total_seconds())
    assert before <= payload.iat <= after
    assert timedelta(days=7) == security.TOKEN_TTL


def test_expired_token_is_refused() -> None:
    now = datetime.now(UTC) - timedelta(seconds=1)
    stale = jwt.encode(
        {
            "sub": "1",
            "iat": now - security.TOKEN_TTL,
            "exp": now,
            "oidc": False,
        },
        security.auth_secret(),
        algorithm=security.ALGORITHM,
    )
    with pytest.raises(jwt.InvalidTokenError):
        security.decode_access_token(stale)


def test_token_oidc_flag_round_trips_both_ways() -> None:
    assert security.decode_access_token(security.create_access_token(3)).oidc is False
    assert security.decode_access_token(security.create_access_token(3, oidc=True)).oidc is True


def test_sso_only_user_rejects_a_password_token_with_exact_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "3")
    with pytest.raises(jwt.InvalidTokenError) as err:
        security.decode_access_token(security.create_access_token(3))
    assert str(err.value) == "SSO sign-in required"
    assert security.decode_access_token(security.create_access_token(3, oidc=True)).sub == "3"


def test_sso_only_mode_rejects_users_outside_the_allow_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MONORI_SSO_ONLY_USER_IDS", "3")
    with pytest.raises(jwt.InvalidTokenError) as err:
        security.decode_access_token(security.create_access_token(4, oidc=True))
    assert str(err.value) == "SSO sign-in required"


def test_secret_file_content_is_stripped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_AUTH_SECRET", raising=False)

    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "monori.db"))
    secret_file = tmp_path / ".auth_secret"
    secret_file.write_text("  padded-secret\n\n")
    assert security.auth_secret() == "padded-secret"


def test_secret_file_absent_writes_a_random_hex_secret(tmp_path: Path) -> None:
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.delenv("MONORI_AUTH_SECRET", raising=False)
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "fresh-auth.db"))
    try:
        secret = security.auth_secret()
        stored = (tmp_path / ".auth_secret").read_text().strip()
        assert secret == stored
        assert len(secret) == 64
        assert int(secret, 16) >= 0
        assert (tmp_path / ".auth_secret").stat().st_mode & 0o077 == 0
    finally:
        monkeypatch.undo()


def test_secret_file_race_reads_the_winners_value(tmp_path: Path) -> None:
    path = tmp_path / "secret"

    def losing_generator() -> str:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        with path.open("w") as winner:
            winner.write("winner-secret")
        return "loser-secret"

    assert security.load_or_create_secret_file(path, losing_generator) == "winner-secret"


def test_secret_file_is_created_with_owner_only_mode(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    security.load_or_create_secret_file(path, lambda: "fresh")
    assert (path.stat().st_mode & 0o077) == 0
    assert path.read_text() == "fresh"


def test_secret_file_emptied_and_reraced_then_regenerates(tmp_path: Path) -> None:
    path = tmp_path / "secret"
    path.write_text("   ")
    assert security.load_or_create_secret_file(path, lambda: "regenerated") == "regenerated"
    assert path.read_text() == "regenerated"
