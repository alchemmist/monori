# Copyright (c) 2026
"""Exercise the publisher with a real test APK and no network or publication token."""

import json
import shutil
import sys
import tempfile
from pathlib import Path

from contract import MANIFEST, inspect, require, verify
from publish import publish


def rehearse(folder, version):
    cert = json.loads((folder / MANIFEST).read_bytes())["certificateSha256"]
    public = folder / "test.pem"
    with tempfile.TemporaryDirectory() as tmp:
        remote = Path(tmp)

        def upload(tag, path):
            require(tag == "v" + version and not (remote / path.name).exists(), "Clobber")
            shutil.copyfile(path, remote / path.name)

        def download(url, dest):
            shutil.copyfile(remote / url.split("/")[-1], dest)

        publish(folder, version, upload, download, set())
        publish(folder, version, upload, download, {p.name for p in remote.iterdir()})
        verify(remote, version, cert, public)
        (apk,) = remote.glob("*.apk")
        try:
            inspect(apk, version, "0" * 64)
        except ValueError as exc:
            require(str(exc) == "Unexpected APK signer", str(exc))
        else:
            raise ValueError("Untrusted signer accepted")
        print("Verified simulated publication and retry")


if __name__ == "__main__":
    rehearse(Path(sys.argv[1]), sys.argv[2])
