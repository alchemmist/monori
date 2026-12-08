# Copyright (c) 2026
"""
Pin the encryption-key cache contract the crypto tests never exercised.

`crypto._encryption_key` memoises the derived Fernet key in a module-level
`_key_cache` keyed by the key-file path string. The existing crypto suite only
ever provisions a single key, so three behaviours survived mutation testing:

* the cache key is the per-database path, so two databases never share an entry;
* a warm entry is actually consulted (no redundant key-file reads);
* the value stored on the cache is the freshly derived key.

Each test pins one of those invariants via observable effects (which key a
lookup returns, and how many times the backing loader runs) rather than
asserting internal message text.
"""

from collections.abc import Callable
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

import monori.server.app.db as dbmod
from monori.server.app import crypto
from monori.server.app.crypto import _encryption_key, _key_path


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_ENCRYPTION_KEY", raising=False)
    crypto.clear_key_cache()


def test_key_file_name_is_lower_dotted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Name the persisted key file with the exact on-disk spelling.

    A case-flipped filename is invisible on macOS' case-insensitive filesystem
    but breaks sharing and rotation on Linux, so pin the literal name.
    """
    _clear_env(monkeypatch)
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "monori.db"))
    assert _key_path().name == ".encryption_key"


def test_cache_is_keyed_per_database_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Return the per-path key, never a key cached for a different database.

    Warming the cache for database A then pointing DB_PATH at database B must
    yield B's on-disk key. A mutant that keys the cache on a constant instead
    of the path returns A's key here.
    """
    _clear_env(monkeypatch)
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    key_a = Fernet.generate_key().decode()
    key_b = Fernet.generate_key().decode()
    (dir_a / ".encryption_key").write_text(key_a)
    (dir_b / ".encryption_key").write_text(key_b)

    monkeypatch.setattr(dbmod, "DB_PATH", str(dir_a / "monori.db"))
    crypto.encrypt({"warm": 1})

    monkeypatch.setattr(dbmod, "DB_PATH", str(dir_b / "monori.db"))
    assert _encryption_key() == key_b


def test_warm_cache_avoids_redundant_key_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Derive the key once and reuse it for every later call.

    Three encryptions against one database must read the backing key exactly
    once. Mutants that skip the cache lookup, or that store a falsy value into
    the cache, force a reload on every call.
    """
    _clear_env(monkeypatch)
    monkeypatch.setattr(dbmod, "DB_PATH", str(tmp_path / "monori.db"))

    real_loader = crypto.load_or_create_secret_file
    loads: list[str] = []

    def spy(path: Path, *args: Callable[[], str], **kwargs: str) -> str:
        loads.append(str(path))
        return real_loader(path, *args, **kwargs)

    monkeypatch.setattr(crypto, "load_or_create_secret_file", spy)

    crypto.encrypt({"a": 1})
    crypto.encrypt({"b": 2})
    crypto.encrypt({"c": 3})

    assert loads == [str(tmp_path / ".encryption_key")]
