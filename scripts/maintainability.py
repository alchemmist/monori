# Copyright (c) 2026
"""Compare production syntax trees without executing either revision."""

import io
import os
import subprocess
import sys
import tarfile
from collections import Counter, defaultdict
from pathlib import Path

import tree_sitter_python as python
import tree_sitter_rust as rust
import tree_sitter_typescript as ts
from tree_sitter import Language, Parser

PARSERS = {
    ".py": Parser(Language(python.language())),
    ".rs": Parser(Language(rust.language())),
    ".ts": Parser(Language(ts.language_typescript())),
    ".tsx": Parser(Language(ts.language_tsx())),
}
FUNCTIONS = {
    "function_definition",
    "function_declaration",
    "method_definition",
    "function_item",
    "arrow_function",
    "function_expression",
    "closure_expression",
    "lambda",
    "generator_function_declaration",
}
BRANCHES = {
    "if_statement",
    "if_expression",
    "elif_clause",
    "for_statement",
    "for_expression",
    "while_statement",
    "while_expression",
    "loop_expression",
    "do_statement",
    "for_in_statement",
    "conditional_expression",
    "ternary_expression",
    "except_clause",
    "catch_clause",
    "switch_case",
    "case_clause",
    "match_arm",
    "for_in_clause",
    "if_clause",
    "&&",
    "||",
    "and",
    "or",
}
WINDOW = 70


def analyze(path, data):
    root = PARSERS[Path(path).suffix].parse(data).root_node
    if root.has_error:
        print(f"Parser recovery used in {path!r}; scores are approximate")
    tokens, lines, scores = [], [], {}
    counts = Counter()

    def visit(node, scope):
        kind = node.type
        if "comment" in kind:
            return 0
        if not node.child_count:
            tokens.append(node.text)
            lines.append(node.start_point.row + 1)
            return int(kind in BRANCHES)
        function = kind in FUNCTIONS
        if function or kind in {"class_definition", "class_declaration", "impl_item"}:
            name = node.child_by_field_name("name") or node.child_by_field_name("type")
            if not name and node.parent:
                name = node.parent.child_by_field_name("name")
            label = name.text.decode() if name else kind
            counts[scope, label] += 1
            scope = (*scope, (label, counts[scope, label]))
        score = int(kind in BRANCHES) + sum(visit(child, scope) for child in node.children)
        if function:
            scores[scope] = (score + 1, node.start_point.row + 1)
            return 0
        return score

    visit(root, ())
    return scores, tokens, lines


def git(*args):
    return subprocess.check_output(["git", *args])


def snapshot(ref):
    archive = git("archive", ref, "server/app", "web/src", "kernel/src")
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        for entry in files:
            path = Path(entry.name)
            if not entry.isfile() or path.suffix not in PARSERS:
                continue
            if {"tests", "fixtures", "generated", "__tests__"}.intersection(path.parts):
                continue
            if path.stem.endswith((".test", ".spec", ".generated")) or path.name.startswith(
                "test_"
            ):
                continue
            yield entry.name, analyze(entry.name, files.extractfile(entry).read())


def windows(files):
    index = defaultdict(list)
    for path, (_, tokens, _) in files.items():
        lang = Path(path).suffix.replace(".tsx", ".ts")
        for start in range(len(tokens) - WINDOW + 1):
            index[hash((lang, tuple(tokens[start : start + WINDOW])))].append((path, start))
    return index


def clones(before, after):
    old = windows(before)
    runs = defaultdict(set)
    for key, places in windows(after).items():
        previous = old.get(key, ())
        if len(places) <= max(1, len(previous)):
            continue
        budget = Counter(path for path, _ in previous)
        ordered = sorted(places, key=lambda pair: pair[0] not in budget)
        source, offset = ordered[0]
        for path, start in ordered:
            budget[path] -= 1
            if budget[path] >= 0 or (source, offset) == (path, start):
                continue
            if source == path and start - offset < WINDOW:
                continue
            if after[path][1][start : start + WINDOW] != after[source][1][offset : offset + WINDOW]:
                continue
            runs[path, source, start - offset].add(start)
    for (path, source, delta), starts in runs.items():
        lines = after[path][2]
        for start in sorted(starts):
            if start - 1 in starts:
                continue
            end = start
            while end + 1 in starts:
                end += 1
            last = lines[end + WINDOW - 1]
            if last - lines[start] >= 9:
                other = after[source][2][start - delta]
                yield path, lines[start], f"Duplicate through line {last}; matches {source}:{other}"


def complexity(before, after):
    for path, (scores, _, _) in after.items():
        previous = before.get(path, ({},))[0]
        for scope, (score, line) in scores.items():
            old = previous.get(scope, (0,))[0]
            if score > max(10, old):
                yield path, line, f"{scope[-1][0]} complexity: {old} -> {score}"


def debt(files):
    return sum(
        max(0, score - 10) for scores, _, _ in files.values() for score, _ in scores.values()
    )


def main(base, head):
    base = git("merge-base", base, head).decode().strip()
    before, after = dict(snapshot(base)), dict(snapshot(head))
    names = (
        git("diff", "--name-status", "-z", "--diff-filter=R", "-M", base, head).decode().split("\0")
    )
    renames = dict(zip(names[1::3], names[2::3], strict=True))
    before = {renames.get(path, path): item for path, item in before.items()}
    duplicates = list(clones(before, after))
    growth = list(complexity(before, after))
    summary = (
        f"Complexity debt: {debt(before)} → {debt(after)}; "
        f"complexity regressions: {len(growth)}; new duplicate ranges: {len(duplicates)}"
    )
    print(summary)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as report:
            print(summary, file=report)
    for path, line, message in growth + duplicates:
        escaped = (
            path.replace("%", "%25")
            .replace("\n", "%0A")
            .replace("\r", "%0D")
            .replace(",", "%2C")
            .replace(":", "%3A")
        )
        print(f"::warning file={escaped},line={line}::{message.splitlines()[0]}")


if __name__ == "__main__":
    main(sys.argv[1], os.getenv("QG_HEAD_SHA") or "HEAD")
