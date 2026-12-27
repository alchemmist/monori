# Copyright (c) 2026
"""Validate the immutable production delta before any candidate code runs."""

import os
import re
import subprocess
import sys
from pathlib import Path

from train import REPO, current_deployment, production, require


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
    if re.fullmatch("hotfix/[a-zA-Z0-9_-]+", ref):
        return git("rev-parse", "--verify", f"refs/remotes/origin/{ref}")
    require(re.fullmatch("[0-9a-f]{40}", ref), "Use hotfix/name or a full SHA")
    return ref


if __name__ == "__main__":
    base = production()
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
        sha = resolve(sys.argv[2])
        validate(base, sha)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print(f"base={base}\nsha={sha}\nprevious={record['id']}", file=out)
        print(f"https://github.com/{REPO}/compare/{base}...{sha}")
