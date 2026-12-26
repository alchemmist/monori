# Copyright (c) 2026
"""Check import resolution with a regular installation behind the mutants directory."""

import os
import tomllib
from importlib import invalidate_caches
from importlib.machinery import PathFinder
from pathlib import Path

ROOT = Path(os.environ.get("MONORI_REPOSITORY_ROOT", Path(__file__).resolve().parents[2]))


def test_mutated_packages_take_precedence_over_installed_packages(tmp_path: Path) -> None:
    profile = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["mutmut"]
    sandbox = tmp_path / "mutants"
    installed = tmp_path / "site-packages"
    for package in ("server", "ci"):
        marker = f"monori/{package}/__init__.py"
        for tree in (sandbox, installed):
            target = tree / marker
            target.parent.mkdir(parents=True)
            if tree == installed or marker in profile["also_copy"]:
                target.touch()
    search = [str(tree / "monori") for tree in (sandbox, installed)]
    invalidate_caches()
    for package in ("server", "ci"):
        marker = f"monori/{package}/__init__.py"
        spec = PathFinder.find_spec(f"monori.{package}", search)
        assert spec is not None
        assert spec.origin == str(sandbox / marker)


def test_mutated_packages_retain_importable_test_helpers() -> None:
    profile = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["mutmut"]
    for package in ("server", "ci"):
        tests = f"{package}/tests"
        assert tests in profile["pytest_add_cli_args_test_selection"]
        assert tests in profile["also_copy"]
        assert f"monori/{tests}" in profile["also_copy"]
        assert f"monori/{tests}" not in profile["pytest_add_cli_args_test_selection"]
