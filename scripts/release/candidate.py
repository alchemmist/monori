# Copyright (c) 2026
"""Bind the published image set to its verified train and exact publisher attempt."""

import json
import os
import re
import sys
from pathlib import Path

from deployment import valid_set
from train import REPO, gitops, require


def identity():
    fields = {
        "train": "TRAIN_ID",
        "archive": "ARCHIVE_ID",
        "publisher": "GITHUB_RUN_ID",
        "attempt": "PUBLISH_ATTEMPT" if "PUBLISH_ATTEMPT" in os.environ else "GITHUB_RUN_ATTEMPT",
    }
    identifiers = {key: os.environ[name] for key, name in fields.items()}
    for value in identifiers.values():
        require(re.fullmatch(r"[1-9][0-9]*", value), "Invalid source run or artifact")
    base, revision = os.environ["BASE_SHA"], os.environ["SOURCE_SHA"]
    require(re.fullmatch(r"[0-9a-f]{40}", base), "Invalid production base")
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "Invalid candidate")
    digest = os.environ["ARCHIVE_DIGEST"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "Invalid train digest")
    return {
        "repository": REPO,
        "base": base,
        "revision": revision,
        "archive_digest": digest,
        **identifiers,
    }


def manifest(directory):
    source = identity()
    images = json.loads((directory / "images.json").read_bytes())
    valid_set(source["revision"], images)
    require(len(set(images.values())) == 3, "Expected separate service images")
    return {**source, "images": images}


def render(stage, text, release):
    require(stage in ("dev", "prestable"), "Unknown release stage")
    require(text.count(f"\nreleaseStage: {stage}\n") == 1, "Wrong stage values")
    old_sha, previous = gitops(text)
    sha, images = valid_set(release["revision"], release["images"])
    lines = text.splitlines(keepends=True)
    section = None
    for index, line in enumerate(lines):
        if line.startswith("  ") and line.strip().rstrip(":") in images:
            section = line.strip().rstrip(":")
        elif section and line.startswith("    tag: "):
            lines[index] = line.replace(old_sha, sha)
        elif section and line.startswith("    digest: "):
            lines[index] = line.replace(previous[section], images[section])
            section = None
    result = "".join(lines)
    require(gitops(result) == (sha, images), "Incomplete stage image update")
    return result


def main(mode, directory):
    path = directory / "release.json"
    expected = manifest(directory)
    if mode == "seal":
        with path.open("x") as output:
            json.dump(expected, output, sort_keys=True)
            output.write("\n")
        return
    require(json.loads(path.read_bytes()) == expected, "Release provenance mismatch")
    if mode == "verify":
        return
    require(mode in ("dev", "prestable"), "Unknown manifest action")
    stage = Path(f"deploy/monori/stages/{mode}.yaml")
    require(not stage.is_symlink(), "Unexpected stage symlink")
    stage.write_text(render(mode, stage.read_text(), expected))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
