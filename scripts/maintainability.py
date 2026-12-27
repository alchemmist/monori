# Copyright (c) 2026
"""Adapt jscpd and rust-code-analysis reports to blocking pull request checks."""

import argparse
import json
import os
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from html import escape

ROOTS = ["server/app", "web/src", "kernel/src"]
EXCLUDE = ["**/*.test.*", "**/*.spec.*", "**/tests/**", "**/fixtures/**", "**/generated/**"]


def relative(tree, name):
    path = Path(name)
    if path.is_absolute():
        path = path.resolve().relative_to(tree.resolve())
    return path.as_posix()


def renamed_paths(raw):
    fields = iter(os.fsdecode(raw).removesuffix("\0").split("\0") if raw else [])
    return {old: new for _, old, new in zip(fields, fields, fields, strict=True)}


def annotate(path, line, text):
    def encoded(value):
        return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    prop = encoded(path).replace(":", "%3A").replace(",", "%2C")
    print(f"::error file={prop},line={int(line)}::{encoded(text)}")
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as report:
            detail = escape(f"{path}:{line} {text}").replace("\n", " ").replace("\r", " ")
            print(f"<pre>{detail}</pre>", file=report)


def duplicates(base, tree, out):
    subprocess.run(
        [
            "npx",
            "--yes",
            "jscpd@5.4.4",
            "--baseline-from-ref",
            base,
            "--new-only",
            "-m",
            "weak",
            "-k",
            "70",
            "-l",
            "10",
            "-r",
            "json",
            "-o",
            out,
            "-i",
            ",".join(EXCLUDE),
            "-f",
            "python,typescript,tsx,rust",
            *ROOTS,
        ],
        cwd=tree,
        check=True,
    )
    clones = json.loads((out / "jscpd-report.json").read_text())["duplicates"]
    for clone in clones:
        a, b = clone["firstFile"], clone["secondFile"]
        left, right = relative(tree, a["name"]), relative(tree, b["name"])
        annotate(left, a["start"], f"Duplicate of {right}:{b['start']}")
        annotate(right, b["start"], f"Duplicate of {left}:{a['start']}")
    return len(clones), f"jscpd: {len(clones)} new duplicates"


def scores(node, scope):
    occurrences = Counter()
    for child in node["spaces"]:
        name = child["name"] or "<anonymous>"
        occurrences[name] += 1
        key = (*scope, (name, occurrences[name]))
        if child["kind"] == "function":
            total = child["metrics"]["cyclomatic"]["sum"]
            nested = sum(item["metrics"]["cyclomatic"]["sum"] for item in child["spaces"])
            yield key, (int(total - nested), child["start_line"])
        yield from scores(child, key)


def metrics(tree, out, renames):
    out.mkdir()
    subprocess.run(
        [
            "rust-code-analysis-cli",
            "-m",
            "-O",
            "json",
            "-o",
            out,
            *[arg for root in ROOTS for arg in ("-p", root)],
            "-X",
            *EXCLUDE,
        ],
        cwd=tree,
        check=True,
    )
    result = {}
    for report in out.rglob("*.json"):
        try:
            node = json.loads(report.read_text())
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid metrics report: {report}") from error
        path = relative(tree, node["name"])
        result.update(scores(node, (renames.get(path, path),)))
    if not result:
        raise ValueError("No function metrics")
    return result


def complexity(old, new):
    def debt(data):
        return sum(max(0, score - 10) for score, _ in data.values())

    count = 0
    for key, (score, line) in new.items():
        previous = old.get(key, (0,))[0]
        if score > max(10, previous):
            count += 1
            annotate(key[0], line, f"{key[-1][0]} complexity: {previous} -> {score}")
    return count, f"Cyclomatic regressions: {count}; debt: {debt(old)} -> {debt(new)}"


def main(tool, base, head):
    base = subprocess.check_output(["git", "merge-base", base, head], text=True).strip()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        tree = root / "source"
        try:
            subprocess.run(["git", "worktree", "add", "--detach", tree, head], check=True)
            if tool == "jscpd":
                return duplicates(base, tree, root)
            names = subprocess.check_output(
                ["git", "diff", "--name-status", "-z", "--diff-filter=R", "-M", base, head]
            )
            new = metrics(tree, root / "head", {})
            subprocess.run(["git", "checkout", "--detach", base], cwd=tree, check=True)
            old = metrics(tree, root / "base", renamed_paths(names))
            return complexity(old, new)
        finally:
            if (tree / ".git").is_file():
                subprocess.run(["git", "worktree", "remove", "--force", tree], check=True)


def publish(count, summary):
    print(summary)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as report:
            print(summary, file=report)
    return 1 if count else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=["jscpd", "rust-code-analysis"])
    parser.add_argument("base")
    parser.add_argument("head", nargs="?", default="HEAD")
    raise SystemExit(publish(*main(**vars(parser.parse_args()))))
