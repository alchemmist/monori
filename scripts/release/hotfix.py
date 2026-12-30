# Copyright (c) 2026
"""Resolve a manual deployment to an immutable commit and production baseline."""

import os
import re
import subprocess
import sys

from train import REPO, api, current_deployment, production, require


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def resolve(ref):
    """Resolve literal repository refs only, never arbitrary Git revision expressions."""
    ref = ref.strip()
    require(ref and not ref.startswith("-"), "Enter a branch, tag or commit SHA")
    refs = set(
        git("for-each-ref", "--format=%(refname)", "refs/remotes/origin", "refs/tags").splitlines()
    )
    branch = "refs/remotes/origin/" + ref.removeprefix("refs/heads/")
    tag = "refs/tags/" + ref.removeprefix("refs/tags/")
    names = [branch, tag]
    if ref.startswith("refs/"):
        names = (
            [branch]
            if ref.startswith("refs/heads/")
            else [ref]
            if ref.startswith("refs/tags/")
            else []
        )
    matches = [name for name in names if name in refs and name != "refs/remotes/origin/HEAD"]
    require(len(matches) <= 1, "Ambiguous name: use refs/heads/name or refs/tags/name")
    if matches:
        return git("rev-parse", "--verify", matches[0] + "^{commit}")
    require(re.fullmatch("[a-fA-F0-9]{7,40}", ref), "Unknown branch, tag or SHA")
    objects = git("rev-parse", "--disambiguate=" + ref.lower()).splitlines()
    if not objects and len(ref) == 40:
        require(api(f"repos/{REPO}/git/commits/{ref}")["sha"] == ref.lower(), "Unknown commit")
        return ref.lower()
    require(
        len(objects) == 1 and git("cat-file", "-t", objects[0]) == "commit",
        "Unknown or ambiguous SHA",
    )
    return objects[0]


if __name__ == "__main__":
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch", "Manual dispatch required")
    base = production(allow_rollback=True)
    record = current_deployment()
    require(record and record["sha"] == base, "Confirmed production required")
    require(sys.argv[1] == "--check", "Expected --check")
    sha = resolve(sys.argv[2])
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"base={base}\nsha={sha}\nprevious={record['id']}", file=out)
    print(f"Production: `{base}` → **`{sha}`**  ")
    print(f"[Review exact tree changes](https://github.com/{REPO}/compare/{base}..{sha})")
    print(
        "\nFast deploy: review migrations, data compatibility and rollback safety before approval."
    )
