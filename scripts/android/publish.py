# Copyright (c) 2026
"""Append only; the manifest is the commit marker. Never edit or create a release."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from contract import MANIFEST, ROOT, digest, filename, require, run
from version import code


def publish(folder, version, upload, download, existing):
    tag = "v" + version
    for name in [filename(version), "android-SHA256SUMS", MANIFEST + ".sig", MANIFEST]:
        path = folder / name
        if name not in existing:
            require(MANIFEST not in existing, "Published release is incomplete")
            upload(tag, path)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / name
            download(f"{ROOT}/download/{tag}/{name}", dest)
            require(digest(dest) == digest(path), f"Public asset mismatch: {name}")


def personal(folder, version, upload, download, existing):
    tag = "v" + version
    name = f"Monori-{version}-ios-unsigned.ipa"
    sums = "ios-SHA256SUMS"
    require({p.name for p in folder.iterdir()} == {name, sums}, "Unexpected personal artifact")
    require(all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "Unexpected link")
    expected = os.environ["EXPECTED_DIGEST"]
    require(digest(folder / name) == expected, "Personal IPA digest mismatch")
    require((folder / sums).read_bytes() == f"{expected}  {name}\n".encode(), "Bad IPA checksums")
    for asset in (name, sums):
        if asset not in existing:
            upload(tag, folder / asset)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / asset
            download(f"{ROOT}/download/{tag}/{asset}", dest)
            require(digest(dest) == digest(folder / asset), f"Public asset mismatch: {asset}")


def main(version, folder, *, ios=False):
    tag = "v" + version
    current = code(version)
    pages = json.loads(
        run("gh", "api", "--paginate", "--slurp", "repos/alchemmist/monori/releases?per_page=100")
    )
    stable = [r for page in pages for r in page if not r["draft"] and not r["prerelease"]]
    (release,) = [r for r in stable if r["tag_name"] == tag]
    require(
        run("git", "rev-parse", tag + "^{commit}").strip() == os.environ["GITHUB_SHA"],
        "Tag changed",
    )
    for r in stable:
        if any(a["name"] == MANIFEST for a in r["assets"]):
            require(code(r["tag_name"].removeprefix("v")) <= current, "Newer Android release")

    def upload(tag, path):
        run("gh", "release", "upload", tag, path)

    def download(url, dest):
        subprocess.run(
            [
                "curl",
                "-q",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "-fsSL",
                "--retry",
                "4",
                "--retry-all-errors",
                "--max-time",
                "180",
                "-o",
                dest,
                url,
            ],
            check=True,
            env={"PATH": os.environ["PATH"]},
        )

    append = personal if ios else publish
    append(folder, version, upload, download, {a["name"] for a in release["assets"]})


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), ios=sys.argv[3:] == ["--personal"])
