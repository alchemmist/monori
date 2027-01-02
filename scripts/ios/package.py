"""
Package only the unsigned personal-team device variant, never a store archive.
"""

import argparse
import hashlib
import os
import stat
import zipfile
from pathlib import Path

from release import ARCHIVE, settings, verify


def package(archive: Path, folder: Path, version: str, build: str) -> Path:
    config = settings(True, build)
    if config["version"] != version:
        raise ValueError("Personal IPA version mismatch")
    verify(archive, config, True, personal=True)
    app = archive / "Products/Applications/Monori.app"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = folder / f"Monori-{version}-ios-unsigned.ipa"
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as ipa:
        for path in sorted(app.rglob("*")):
            if path.is_symlink() or path.name in {"embedded.mobileprovision", "_CodeSignature"}:
                raise ValueError("Unexpected signing material or symbolic link")
            if path.is_file():
                ipa.write(path, Path("Payload") / path.relative_to(app.parent))
    with zipfile.ZipFile(output) as ipa:
        mode = ipa.getinfo("Payload/Monori.app/Monori").external_attr >> 16
        if not mode & stat.S_IXUSR or ipa.testzip() is not None:
            raise ValueError("Invalid IPA executable or archive checksum")
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    with (folder / "ios-SHA256SUMS").open("x", encoding="ascii") as checksums:
        checksums.write(f"{digest}  {output.name}\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    path = package(ARCHIVE, args.destination, os.environ["VERSION"], os.environ["IOS_BUILD_NUMBER"])
    print(hashlib.sha256(path.read_bytes()).hexdigest())
