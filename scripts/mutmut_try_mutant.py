#!/usr/bin/env python3
"""Re-measure one surviving mutant against the tests that should have caught it.

A surviving mutant means one of two things, and the remedy is the opposite for
each: either no test distinguishes the mutant from the original, so a test is
missing; or no test can, because the surrounding code already decides the
answer at that point. The second kind is an equivalent mutant, permanently
unkillable, and telling the two apart by reading is unreliable - it takes
running the mutant.

This takes one mutant out of the mutmut cache (the mutants/ directory a finished
or seeded sweep leaves at the repository root), applies it to the live tree, runs
the tests you name, and puts the file back. KILLED means the tests do
discriminate, so the cached verdict is stale and nothing further is needed.
SURVIVED means the verdict still holds, and the question becomes whether the
mutation is equivalent or the gap is real.

    uv run python scripts/mutmut_try_mutant.py server/app/workbook/parser.py \
        x__layout_bases__mutmut_6 server/tests/unit/test_workbook_parser_survivors.py

    uv run python scripts/mutmut_try_mutant.py server/app/workbook/parser.py --list

mutmut stores, per mutant, the span of the real source file it replaces (in the
.meta beside the source) and a generated function holding the replacement. The
original and mutant functions for one helper have statement-for-statement
identical bodies apart from the mutation, so the replacement line is read from
the mutant body at the same offset the span line sits below the original body.

Run from the repository root, with no sweep in progress: the file is rewritten
for the length of the test run, so a sweep running alongside would measure
mutated code.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

# A finished or seeded sweep leaves mutants/ at the repository root; the generated
# source and its .meta mirror the source tree under a package directory (monori/).
CACHE = Path("mutants")
# A mutant's name is its helper's name with a trailing `__mutmut_<n>` counter; the
# untouched twin is the same name with that counter replaced by `__mutmut_orig`. The
# helper part varies in shape - module helpers are `x_<name>`, class methods carry a
# `ǁ` separator between class and method - so the counter suffix is the one constant.
_MUTANT_SUFFIX = re.compile(r"__mutmut_\d+$")


def repo_root() -> Path:
    """Walk up from here to the directory that holds the mutmut cache, if any."""
    for candidate in (Path.cwd(), *Path.cwd().parents):
        if (candidate / CACHE).is_dir():
            return candidate
    return Path.cwd()


def load_meta(root: Path, source: Path) -> dict:
    """Read the .meta that records every mutant's verdict and source span for one file."""
    for meta_path in sorted(root.glob(f"{CACHE}/**/{source}.meta")):
        with meta_path.open() as handle:
            return json.loads(handle.read())
    return {}


def load_generated(root: Path, source: Path) -> list[str]:
    """Read the generated functions (original plus every mutant) mutmut built for one file."""
    for gen_path in sorted(root.glob(f"{CACHE}/**/{source}")):
        if gen_path.suffix in {".meta", ".spans"}:
            continue
        return gen_path.read_text().splitlines()
    return []


def survivors(meta: dict) -> list[str]:
    """Return the mutants cached as survived (exit code 0), grouped by their helper."""
    exit_codes = meta.get("exit_code_by_key", {})
    names = [key.rsplit(".", 1)[1] for key, code in exit_codes.items() if code == 0]
    # Group by helper (name with the counter stripped) so a cluster of survivors in
    # one function reads together, then by counter number rather than by text.
    return sorted(names, key=lambda name: (_MUTANT_SUFFIX.sub("", name), len(name), name))


def body(generated: list[str], name: str) -> list[str]:
    """Return the non-blank body lines of the generated function `name`, signature excluded."""
    suffix = f"def {name}("
    start = next((i for i, line in enumerate(generated) if suffix in line), None)
    if start is None:
        return []
    # A method's def is indented under its class wrapper and preceded by a decorator,
    # so find the line by containment, not from column zero. Step to the def's closing
    # colon: from the opening paren, nesting returns to zero exactly where it closes.
    depth = 0
    head = start
    while True:
        depth += generated[head].count("(") - generated[head].count(")")
        if depth <= 0 and generated[head].rstrip().endswith(":"):
            break
        head += 1
    body_start = head + 1
    # Skip a leading docstring by matching its own delimiters rather than its text:
    # a generated summary is reworded and can itself contain triple quotes, so the
    # only reliable end is the first closing delimiter on a line that is not opening.
    if generated[body_start].lstrip().startswith('"""'):
        closing = body_start
        if generated[closing].count('"""') < 2:
            closing += 1
            while '"""' not in generated[closing]:
                closing += 1
        body_start = closing + 1
    # A method's generated body sits one level deeper than a module function's, inside
    # a class wrapper, so take the indent from the first real line rather than assume.
    first = next((line for line in generated[body_start:] if line.strip()), "")
    indent = first[: len(first) - len(first.lstrip())]
    lines = []
    for line in generated[body_start:]:
        # The function ends at the first line no longer indented under it. Inner blank
        # lines are dropped but never end the body, so the original and the mutant keep
        # the same statements in the same order and their offsets line up.
        if line.strip() and not line.startswith(indent):
            break
        if line.strip():
            lines.append(line)
    return lines


def replacement_line(generated: list[str], mutant: str, source_line: str) -> str | None:
    """Return the single line the mutant substitutes for `source_line`, or None if not one line."""
    match = _MUTANT_SUFFIX.search(mutant)
    if match is None:
        return None
    original_name = _MUTANT_SUFFIX.sub("__mutmut_orig", mutant)
    original_body = body(generated, original_name)
    mutant_body = body(generated, mutant)
    if not original_body or len(original_body) != len(mutant_body):
        return None
    offset = next(
        (i for i, line in enumerate(original_body) if line.rstrip() == source_line.rstrip()), None
    )
    if offset is None or mutant_body[offset].rstrip() == original_body[offset].rstrip():
        return None
    return mutant_body[offset]


# The top-level packages this tool re-measures: each is a package directory at the
# repository root (server, ci, common), so a source's first path part names its root.
TOP_LEVEL_PACKAGES = ("server", "ci", "common")


def resolve_module_file(source: Path) -> Path | None:
    """The file `source` actually resolves to when imported, or None if unresolvable.

    The tests import these packages by their root name (server.app..., ci.lib..., common...)
    with the repository root on the path, so the interpreter loads the file at
    <root package __path__>/<rest of the source path>. Resolving that same file here says
    whether this checkout is the one the tests would import, which is what makes the
    mutation observable. The `monori.*` layout mutmut writes into its sandbox is not what
    an import from a checkout loads, so resolution goes through the root package path.
    """
    if not source.parts or source.parts[0] not in TOP_LEVEL_PACKAGES:
        return None
    try:
        spec = importlib.util.find_spec(source.parts[0])
    except (ImportError, ValueError, ModuleNotFoundError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    package_root = Path(list(spec.submodule_search_locations)[0]).resolve()
    return package_root / source.relative_to(source.parts[0])


def pyc_for(module_file: Path) -> Path:
    """Where Python caches this module's bytecode, per PEP 3147 (never a __source__ suffix).

    A bytecode file is reused when its recorded source size and mtime still match, so an
    equal-length edit inside the same mtime second can leave the original bytecode served.
    Removing this file before and after the swap forces Python to read the real source.
    """
    return Path(importlib.util.cache_from_source(str(module_file)))


def main() -> int:
    """Apply one cached mutant to the live tree, re-measure it, and restore the file."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="path of the mutated file, relative to the repository root")
    parser.add_argument("mutant", nargs="?", help="mutant name to apply and re-measure")
    parser.add_argument("tests", nargs="*", help="test files or -k expressions to run against it")
    parser.add_argument(
        "--list", action="store_true", help="list the cached survivors for this file and exit"
    )
    args = parser.parse_args()

    root = repo_root()
    source = Path(args.source)
    module_file = resolve_module_file(source)
    if module_file is not None and module_file != source.resolve():
        print(
            f"{source} resolves for import to {module_file}, not this checkout;\n"
            "the mutation would go unseen - run from the checkout the tests import"
        )
        return 2
    meta = load_meta(root, source)
    if not meta:
        print(f"no cached sweep for {source}; seed mutants/ first (scripts/mutmut_seed_cache.py)")
        return 2

    if args.list or args.mutant is None:
        names = survivors(meta)
        print(f"{len(names)} survivors cached in {source}:")
        for name in names:
            print(f"  {name}")
        return 0

    mutant = args.mutant
    if not args.tests:
        print("name the tests to run against the mutant")
        return 2

    # The cache keys each mutant as <dotted.module>.<name>; match on the trailing name.
    key = next((k for k in meta["exit_code_by_key"] if k.endswith(f".{mutant}")), None)
    if key is None:
        print(f"{mutant} is not in the cache for {source}")
        return 2
    start_row, _start_col, end_row, _end_col = meta["source_span_by_key"][key]
    if start_row != end_row:
        print("this mutant spans several lines; apply it by hand")
        return 2

    live_lines = source.read_text().splitlines()
    source_line = live_lines[start_row - 1]
    generated = load_generated(root, source)
    new_line = replacement_line(generated, mutant, source_line)
    if new_line is None:
        print("cannot reduce this mutant to one line; re-measure this file or apply it by hand")
        return 2

    print(f"  {mutant}   cached verdict: survived")
    print(f"    - {source_line.strip()}")
    print(f"    + {new_line.strip()}")

    backup = source.with_name(source.name + ".mutmut-try.bak")
    pyc = pyc_for(module_file) if module_file is not None else None

    def run_tests() -> subprocess.CompletedProcess[str]:
        # A stale bytecode file whose recorded size and mtime still match the source can
        # be served in place of the real code, so clear it around every run that reads it.
        if pyc is not None:
            pyc.unlink(missing_ok=True)
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *args.tests],
            capture_output=True,
            text=True,
            check=False,
        )

    def tail(proc: subprocess.CompletedProcess[str]) -> str:
        summary = [
            line
            for line in proc.stdout.splitlines()
            if "passed" in line or "failed" in line or "error" in line
        ]
        return summary[-1] if summary else (proc.stdout or proc.stderr)[-300:]

    shutil.copy2(source, backup)
    try:
        # The baseline has to pass before the mutant means anything: a test that already
        # fails on the untouched source would fail identically with the mutant in place,
        # and that failure says nothing about whether the mutation was caught.
        baseline = run_tests()
        if baseline.returncode != 0:
            print(f"  baseline failing on the original source; no verdict ({tail(baseline)})")
            return 2
        live_lines[start_row - 1] = new_line
        source.write_text("\n".join(live_lines) + "\n")
        proc = run_tests()
    finally:
        shutil.move(backup, source)
        if pyc is not None:
            pyc.unlink(missing_ok=True)

    # Pytest reserves exit codes 2-5 for invocation errors (interrupt, no tests collected,
    # internal or usage error) rather than test failures; those are not kills.
    if proc.returncode == 0:
        verdict, code = "SURVIVED", 1
    elif proc.returncode == 1:
        verdict, code = "KILLED", 0
    else:
        print(f"  measurement error (pytest exit {proc.returncode}): {tail(proc)}")
        print(f"    {proc.stderr.strip()[-400:]}")
        return 2
    print(f"  {verdict}   {tail(proc)}")
    return code


if __name__ == "__main__":
    sys.exit(main())
