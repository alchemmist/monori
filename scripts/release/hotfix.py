# Copyright (c) 2026
"""Validate the immutable production delta before any candidate code runs."""

import os
import re
import subprocess
import sys
from pathlib import Path

from train import REPO, api, current_deployment, production, require


SIGNAL = ".github/workflows/hotfix-signal.yml"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def validate(base, sha):
    for value in (base, sha):
        require(re.fullmatch("[a-f0-9]{40}", value), "Expected a full commit SHA")
    require(git("merge-base", base, sha) == base, "Not based on live production")
    require(not git("rev-list", "--merges", f"{base}..{sha}"), "No merge commits")
    files = git("diff", "--no-renames", "--name-only", "-z", base, sha).split("\0")[:-1]
    if SIGNAL in files:
        require(
            git("rev-parse", f"{sha}:{SIGNAL}") == git("rev-parse", f"HEAD:{SIGNAL}"),
            "Modified trigger",
        )
        files.remove(SIGNAL)
    require(0 < len(files) <= 20, "Expected 1-20 application files")
    for path in files:
        require(
            re.fullmatch(
                r"(?:(?:server/(?:app|tests)|common)/[\w./-]+\.py|web/src/[\w./-]+\.(?:tsx?|jsx?|css|vue))",
                path,
            ),
            f"Unsupported file: {path!r}",
        )
    require(not git("diff", "--diff-filter=T", "--name-only", base, sha), "File type change")
    require(
        not any(
            line.startswith("120000 ")
            for line in git("ls-tree", "-r", sha, "--", *files).splitlines()
        ),
        "Symlink",
    )
    git("diff", "--check", base, sha)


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


def candidate(base, source, manual):
    if manual:
        return resolve(source)
    validate(base, source)
    return source


if __name__ == "__main__":
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    base = production(allow_rollback=manual)
    record = current_deployment()
    require(record and record["sha"] == base, "Confirmed production required")
    if sys.argv[1] == "--create":
        name = sys.argv[2]
        require(re.fullmatch("[a-zA-Z0-9_-]+", name), "Invalid name")
        git("fetch", "origin", base)
        target = "../hotfix-" + name
        git("worktree", "add", "-b", "hotfix/" + name, target, base)
        if not (Path(target) / SIGNAL).exists():
            git(
                "-C",
                target,
                "restore",
                "--source=" + git("rev-parse", "HEAD"),
                "--staged",
                "--worktree",
                SIGNAL,
            )
        print(
            f"cd {target}  # commit the staged trigger together with the fix, then git push -u origin HEAD"
        )
    else:
        require(sys.argv[1] == "--check", "Expected --check")
        sha = candidate(base, sys.argv[2], manual)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print(f"base={base}\nsha={sha}\nprevious={record['id']}", file=out)
        print(f"Production: `{base}` → **`{sha}`**  ")
        print(f"[Review exact tree changes](https://github.com/{REPO}/compare/{base}..{sha})")
        if manual:
            print(
                "\nFast deploy: review migrations, data compatibility and rollback safety before approval."
            )
