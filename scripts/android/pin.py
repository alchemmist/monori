# Copyright (c) 2026
"""
Bind Android's raw updater pin to the independently provisioned signing SPKI.
"""

import base64
import re
import sys
import zipfile
from pathlib import Path

from contract import require


def pin(pem: str) -> str:
    """
    Convert a public SPKI PEM to the Android Gradle property value.
    """
    lines = pem.strip().splitlines()
    require(
        lines
        and lines[0] == "-----BEGIN PUBLIC KEY-----"
        and lines[-1] == "-----END PUBLIC KEY-----",
        "Expected a public SPKI PEM",
    )
    der = base64.b64decode("".join(lines[1:-1]), validate=True)
    # RFC 8410: Ed25519 AlgorithmIdentifier with absent parameters and 32-byte BIT STRING.
    require(der[:-32] == bytes.fromhex("302a300506032b6570032100"), "Expected Ed25519 SPKI")
    return base64.b64encode(der[-32:]).decode("ascii")


def check(apk: Path, expected: str) -> None:
    """
    Reject builds missing the expected public constant in compiled code.
    """
    with zipfile.ZipFile(apk) as archive:
        for entry in archive.infolist():
            if re.fullmatch(r"classes[0-9]*\.dex", entry.filename) and expected.encode(
                "ascii"
            ) in archive.read(entry):
                return
    message = "Missing or mismatched Android updater pin in DEX"
    raise ValueError(message)


if __name__ == "__main__":
    value = pin(sys.stdin.read())
    if len(sys.argv) == 1:
        sys.stdout.write(value + "\n")
    else:
        check(Path(sys.argv[1]), value)
