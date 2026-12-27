#!/usr/bin/env python3
"""Publish a finished mutmut sweep as a cache this tree can resume from.

mutmut keeps its memory in two places: the coverage/dependency map in
mutants/mutmut-stats.json, and one verdict per mutant in mutants/<source>.meta.
Without them every mutant is measured from scratch, which is what makes a full
sweep an overnight job and what stops a second machine from helping with one.
Artifacts of a sweep made elsewhere cannot simply be copied in: mutant
identifiers are positional, so the fourth mutant of x_split is different code as
soon as the function text shifts. This regenerates before it inherits, so the
identifiers it publishes are this tree's own, and an inherited verdict has to
prove that the code and the numbering behind it are unchanged.

    uv run python scripts/mutmut_seed_cache.py --from <older-sweep>/mutants

Run from the repository root. The seed directory is only ever read.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


# The copy scripts/mutmut.sh makes, so the tests generation imports are the real ones.
DIRECTORY_COPIES = [
    ("common", "monori/common"),
    ("ci/lib", "monori/ci/lib"),
    ("ci/quality_graph", "monori/ci/quality_graph"),
    ("server/app", "monori/server/app"),
    ("server/schema", "monori/server/schema"),
    ("server/schema", "server/schema"),
    ("server/migrations", "monori/server/migrations"),
    ("server/tests", "server/tests"),
    ("ci/tests", "ci/tests"),
    ("performance", "performance"),
    ("deploy", "deploy"),
    ("tools/frontend-perf", "tools/frontend-perf"),
    (".github", ".github"),
    ("scripts", "scripts"),
]
FILE_COPIES = [
    ("ci/__init__.py", "ci/__init__.py"),
    ("server/__init__.py", "server/__init__.py"),
    ("server/schema.sql", "server/schema.sql"),
    ("server/schema.sql", "monori/server/schema.sql"),
    ("Makefile", "Makefile"),
    ("pyproject.toml", "pyproject.toml"),
    ("uv.lock", "uv.lock"),
]
# What a cache actually is. A finished sweep leaves test databases, pytest caches and the
# mutated sources next to the metadata, and carrying those over only makes the next run
# inherit files it did not generate.
CACHE_SUFFIXES = (".meta", ".spans")
CACHE_NAMES = ("mutmut-stats.json",)


def read_json(path: Path) -> dict:
    """Read a JSON object, or return an empty one when the file is absent."""
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def copy_cache(seed: Path, destination: Path) -> None:
    """Copy the verdicts and stats of a sweep, leaving the debris of its test runs behind."""
    for path in seed.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix not in CACHE_SUFFIXES and path.name not in CACHE_NAMES:
            continue
        target = destination / path.relative_to(seed)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def build_workspace(repository: Path, seed: Path) -> Path:
    """Copy the repository the way scripts/mutmut.sh does, with the seed cache in place.

    A finished run moves mutants/ into the repository, so generation has to happen
    somewhere else: the workspace holds the seed cache and the repository stays untouched
    until the published cache is known good.
    """
    workspace = Path(tempfile.mkdtemp(prefix="mutmut-seed-"))
    for source, target in DIRECTORY_COPIES:
        origin = repository / source
        if origin.is_dir():
            shutil.copytree(origin, workspace / target, dirs_exist_ok=True)
    for name, target in FILE_COPIES:
        if (repository / name).is_file():
            destination = workspace / target
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repository / name, destination)
    copy_cache(seed, workspace / "mutants")
    return workspace


GENERATION_CHILD = """
import json
import os
import sys

from mutmut.__main__ import (
    config,
    copy_also_copy_files,
    copy_src_dir,
    create_mutants,
    get_mutants_dir,
    setup_source_paths,
    store_lines_covered_by_tests,
)
from mutmut.state import state

# Run exactly the steps mutmut's _run takes to build the mutants, then stop: calling
# create_mutants directly skips the stats, clean-test and mutant-loop phases that follow,
# so preparation never measures anything. Reaching the last line is the completion signal.
sys.argv = ["mutmut", "run"]
config()
os.makedirs(get_mutants_dir(), exist_ok=True)
copy_src_dir()
copy_also_copy_files()
setup_source_paths()
store_lines_covered_by_tests()
create_mutants(1)
with open(os.environ["MUTMUT_HASH_RECORD"], "w", encoding="utf-8") as recorded:
    json.dump(state().current_function_hashes, recorded)
"""


def generate(repository: Path, workspace: Path) -> dict:
    """Generate this tree's mutants in a child process and report its function hashes.

    The child stops at create_mutants, before mutmut would reach its test and mutant
    phases, so preparation costs only the generation. It writes the hash record only once
    generation has completed, so the record's presence is the success signal; if it is
    missing the child died partway and its output is echoed before this gives up. It runs
    separately because mutmut reads its config from the working directory, and the
    repository must not be touched by the experiment.
    """
    script = workspace / "record-generation.py"
    script.write_text(GENERATION_CHILD, encoding="utf-8")
    # Recorded outside mutants/: that directory is published as the cache, and mutmut
    # asserts that it contains nothing it does not recognise.
    hashes_path = workspace / "generated-hashes.json"
    environment = dict(
        os.environ,
        MONORI_REPOSITORY_ROOT=str(repository),
        MUTMUT_HASH_RECORD=str(hashes_path),
    )
    environment.pop("GITHUB_STEP_SUMMARY", None)
    environment.pop("MUTATION_SUMMARY_PATH", None)
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=workspace,
        capture_output=True,
        text=True,
        env=environment,
        check=False,
    )
    if result.returncode != 0 or not hashes_path.is_file():
        sys.stderr.write(result.stdout[-4000:] + "\n" + result.stderr[-2000:] + "\n")
        raise SystemExit(f"mutant generation failed (exit {result.returncode}); no cache published")
    return read_json(hashes_path)


def count_by_function(keys: dict) -> dict:
    """How many mutants each function generated, which is what proves the numbering held."""
    counts: dict[str, int] = {}
    for key in keys:
        function = key.partition("__mutmut_")[0]
        counts[function] = counts.get(function, 0) + 1
    return counts


def proof(seed: Path, workspace: Path, generated_hashes: dict) -> dict:
    """Keep only the seed verdicts this tree can prove, over the freshly generated metadata.

    A verdict is provable when the seed hashed the function it belongs to, this tree hashes
    that function to the same value, and the function generates the same number of mutants
    here. Mutant identifiers are positional, so equal hashes alone would not be enough: the
    same function text under a shifted numbering points at different mutations.
    """
    seeded_stats = read_json(seed / "mutmut-stats.json")
    seeded_hashes = seeded_stats.get("function_hashes", {})
    counters = dict(kept=0, renumbered=0, changed=0, unseen=0, dropped=0)
    for meta_path in sorted((workspace / "mutants").rglob("*.meta")):
        generated = json.loads(meta_path.read_text(encoding="utf-8"))
        relative = meta_path.relative_to(workspace / "mutants")
        seeded_verdicts = read_json(seed / relative).get("exit_code_by_key", {})
        seeded_counts = count_by_function(seeded_verdicts)
        generated_counts = count_by_function(generated.get("exit_code_by_key", {}))
        published: dict[str, int | None] = {}
        for key in generated.get("exit_code_by_key", {}):
            function = key.partition("__mutmut_")[0]
            verdict = seeded_verdicts.get(key)
            if verdict is None:
                counters["unseen" if function in seeded_hashes else "changed"] += 1
                published[key] = None
                continue
            if seeded_hashes.get(function) != generated_hashes.get(function):
                counters["changed"] += 1
                published[key] = None
                continue
            if generated_counts.get(function) != seeded_counts.get(function):
                # The function is unchanged but the numbering moved, which can only mean the
                # operator list changed. Identifiers are positional, so no verdict is safe.
                counters["renumbered"] += 1
                published[key] = None
                continue
            counters["kept"] += 1
            published[key] = verdict
        for key in seeded_verdicts:
            if key not in published:
                counters["dropped"] += 1
        generated["exit_code_by_key"] = published
        meta_path.write_text(json.dumps(generated), encoding="utf-8")
    counters["functions"] = len(seeded_hashes)
    return counters


def publish(staging: Path, published: Path) -> None:
    """Swap the generated cache in for the current one without ever losing the current one.

    Everything is staged beside the destination so each step is a same-filesystem move.
    The old cache is moved aside to a recoverable backup, the new one moved in, and the
    backup removed only once the new cache is in place; a failure along the way puts the
    original back before it is reported.
    """
    backup = published.parent / (published.name + ".seed-backup")
    if backup.exists():
        shutil.rmtree(backup)
    try:
        if published.is_dir():
            shutil.move(str(published), str(backup))
        shutil.move(str(staging), str(published))
    except OSError:
        if backup.is_dir() and not published.exists():
            shutil.move(str(backup), str(published))
        raise
    if backup.is_dir():
        shutil.rmtree(backup, ignore_errors=True)


def main() -> int:
    """Publish a resumable cache under mutants/."""
    parser = argparse.ArgumentParser(description="seed mutants/ from a finished sweep")
    parser.add_argument("--from", dest="seed", type=Path, required=True, help="mutants/ of a finished sweep")
    parser.add_argument("--dry-run", action="store_true", help="report without publishing")
    arguments = parser.parse_args()
    repository = Path(__file__).resolve().parent.parent
    seed = arguments.seed
    if not (seed / "mutmut-stats.json").is_file():
        sys.stderr.write(f"seed: {seed} has no mutmut-stats.json\n")
        return 2
    if not (repository / ".venv" / "bin" / "mutmut").is_file():
        sys.stderr.write("seed: .venv/bin/mutmut is missing; run make setup first\n")
        return 2

    workspace = build_workspace(repository, seed)
    try:
        generated_hashes = generate(repository, workspace)
        counters = proof(seed, workspace, generated_hashes)
        print("seed: " + " ".join(f"{name}={count}" for name, count in sorted(counters.items())))
        if arguments.dry_run:
            return 0
        published = repository / "mutants"
        if published.is_symlink() or published.is_file():
            sys.stderr.write("seed: mutants/ is not a directory this tool can replace\n")
            return 2
        staging = repository / "mutants.seed-staging"
        if staging.is_dir():
            shutil.rmtree(staging)
        shutil.move(str(workspace / "mutants"), str(staging))
        publish(staging, published)
        print(f"seed: published {published}")
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
