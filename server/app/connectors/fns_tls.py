# Copyright (c) 2026
"""Complete the FNS certificate chain without trusting the issuer as a root."""

import os
import shutil
import ssl
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

_ISSUER = Path(__file__).with_name("globalsign-r46-dv-2025.pem")
_NSS = Path(sys.prefix) / "share/monori-fns/cert9.db"


def api_tls() -> ssl.SSLContext:
    """Require a full chain to a trusted root, even with Python's partial-chain default."""
    context = httpx.create_ssl_context()
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cafile=str(_ISSUER))
    return context


@contextmanager
def browser_environment() -> Iterator[dict[str, str | float | bool] | None]:
    """Give only the sync image's FNS browser a private copy of the NSS issuer cache."""
    if not _NSS.is_file():
        yield None
        return
    with TemporaryDirectory() as home:
        directory = Path(home) / ".local/share/pki/nssdb"
        directory.mkdir(parents=True)
        shutil.copyfile(_NSS, directory / "cert9.db")
        yield {**os.environ, "HOME": home, "XDG_DATA_HOME": str(Path(home) / ".local/share")}


def api_client(origin: str, api: str, user_agent: str) -> httpx.Client:
    """Use the same verified certificate chain for receipt and session requests."""
    return httpx.Client(
        base_url=api,
        verify=api_tls(),
        headers={"Origin": origin, "Referer": origin + "/", "User-Agent": user_agent},
        timeout=30,
    )
