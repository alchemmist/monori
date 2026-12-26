# Copyright (c) 2026
"""
A warm mutation cache must never shadow the current checkout.
"""

import shutil
import sys
from pathlib import Path

import pytest

from monori.ci.lib.flaky_tests import SubprocessExecutor


@pytest.mark.parametrize("warm_cache", [False, True])
def test_mutation_workspace_keeps_current_source_newer_than_cached_mutants(
    tmp_path: Path, *, warm_cache: bool
) -> None:
    repo = tmp_path / "worktree with spaces"
    for directory in (
        "common",
        "ci/compute",
        "ci/lib",
        "ci/quality_graph",
        "server/app",
        "server/migrations",
        "server/tests",
        "ci/tests",
        "performance",
        "deploy",
        "tools/frontend-perf",
        ".github",
        "scripts",
        ".venv/bin",
    ):
        (repo / directory).mkdir(parents=True, exist_ok=True)
    for file in (
        "ci/__init__.py",
        "ci/compute/qg.yaml",
        "qg.yaml",
        "server/__init__.py",
        "server/schema.sql",
        "Makefile",
        "pyproject.toml",
    ):
        (repo / file).write_text("")
    for script in ("mutmut.sh", "mutmut_launcher.py"):
        shutil.copyfile(Path("scripts") / script, repo / "scripts" / script)
    (repo / ".venv/bin/python").symlink_to(sys.executable)
    (repo / "server/app/example.py").write_text("VALUE = 2\n")
    if warm_cache:
        cached = repo / "mutants/monori/server/app/example.py"
        cached.parent.mkdir(parents=True)
        cached.write_text("VALUE = 1\n")
    runner = repo / ".venv/bin/mutmut"
    runner.write_text(
        "#!/usr/bin/env python3\n"
        "from pathlib import Path\n"
        "source = Path('monori/server/app/example.py')\n"
        "cached = Path('mutants/monori/server/app/example.py')\n"
        "use_cache = (cached.exists() and\n"
        "    source.stat().st_mtime < cached.stat().st_mtime)\n"
        "chosen = cached if use_cache else source\n"
        "Path('mutants').mkdir(exist_ok=True)\n"
        "Path('mutants/observed.txt').write_text(chosen.read_text())\n"
    )
    runner.chmod(0o755)
    result = SubprocessExecutor().run(
        ("bash", str(repo / "scripts/mutmut.sh"), "run"), str(repo), 30
    )
    assert result.returncode == 0, result.output
    assert (repo / "mutants/observed.txt").read_text() == "VALUE = 2\n"
