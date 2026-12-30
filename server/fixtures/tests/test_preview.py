# Copyright (c) 2026
"""Check disposable Kosm admission without needing a platform secret or network."""

import secrets
import socket
from importlib.resources import files

import pytest
from cryptography.fernet import Fernet, InvalidToken
from psycopg.conninfo import make_conninfo

from monori.server.fixtures.postgres import RefusedError
from monori.server.fixtures.preview import _binding, binding, connection_key

_POD = "monori-pr-822-aaa8f63b-579866d598-22z6d"
_ROLE = "kosm_" + "b" * 32


def _kosm(secret: str, **overrides: str) -> str:
    fields = {
        "user": _ROLE,
        "dbname": _ROLE,
        "password": secret,
        "host": "pg-internal-rw.postgres.svc.cluster.local",
        "port": "5432",
        "sslmode": "verify-full",
        "sslrootcert": "/var/run/kosm/postgres/ca.crt",
        "connect_timeout": "5",
    }
    fields.update(overrides)
    return make_conninfo(**fields)


def test_scope_and_repeatability() -> None:
    first = secrets.token_hex(32)
    role, login = _binding(_kosm(first), "kosm-pr", _POD)
    assert role == _ROLE
    assert login != first
    assert login == _binding(_kosm(first), "kosm-pr", _POD + "a")[1]
    assert login != _binding(_kosm(secrets.token_hex(32)), "kosm-pr", _POD)[1]
    smoke = f"postgresql://kosm_test:{first}@db/kosm_test"
    assert _binding(smoke, "internal-smoke", "monori-beta-smoke")[1] != login
    with pytest.raises(RefusedError):
        _binding(smoke, "kosm-pr", _POD)


@pytest.mark.parametrize(
    "overrides",
    [
        {"host": "production"},
        {"hostaddr": "127.0.0.1"},
        {"sslmode": "require"},
        {"user": "postgres"},
        {"dbname": "monori"},
        {"options": "-crole=postgres"},
        {"password": "short"},
        {"sslrootcert": "/untrusted/ca.pem"},
    ],
)
def test_refuse_dsn_overrides(overrides: dict[str, str]) -> None:
    secret = secrets.token_hex(32)
    with pytest.raises(RefusedError) as error:
        _binding(_kosm(secret, **overrides), "kosm-pr", _POD)
    assert secret not in str(error.value)


def test_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    url = _kosm(secrets.token_hex(32))
    monkeypatch.setenv("MONORI_DATABASE_URL", url)
    monkeypatch.delenv("KOSM_POSTGRES_DSN", raising=False)
    with pytest.raises(RefusedError, match="Missing"):
        binding()
    for mode, host in [("production", _POD), ("kosm-pr", "monori-api"), ("internal-smoke", _POD)]:
        with pytest.raises(RefusedError):
            _binding(url, mode, host)


def test_connection_key_survives_replacement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MONORI_FIXTURE_TARGET", "kosm-pr")
    monkeypatch.setenv("KOSM_POSTGRES_DSN", _kosm(secrets.token_hex(32)))
    monkeypatch.setattr(socket, "gethostname", lambda: _POD)
    key = connection_key()
    assert key != binding()[2]
    token = Fernet(key).encrypt(b"session")
    monkeypatch.setattr(socket, "gethostname", lambda: _POD + "a")
    assert Fernet(connection_key()).decrypt(token) == b"session"
    monkeypatch.setenv("KOSM_POSTGRES_DSN", _kosm(secrets.token_hex(32)))
    with pytest.raises(InvalidToken):
        Fernet(connection_key()).decrypt(token)


def test_installed_server_contains_fixture_migrations() -> None:
    root = files("monori.server").joinpath("postgres")
    revision = int(root.joinpath("revision").read_text())
    versions = sorted(int(path.name[:4]) for path in root.iterdir() if path.name.endswith(".sql"))
    assert versions == list(range(21, revision + 1))
