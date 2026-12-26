# Copyright (c) 2026
"""
Pin executor initialization before the real CLI and preserve its argument handling.
"""

import importlib
import os
import runpy
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(os.environ.get("MONORI_REPOSITORY_ROOT", Path(__file__).resolve().parents[2]))


def test_mutation_launcher_initializes_executor_before_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = tmp_path / "mutmut"
    entry.write_text(
        """
import os
import sys

assert os.environ["EXECUTOR_READY"] == "yes"
assert "concurrent.futures.thread" in sys.modules
assert __name__ == "__main__"
assert sys.argv == [__file__, "run", "--max-children", "2", "example.*"]
sys.exit(17)
"""
    )
    original = importlib.import_module

    def observe(name: str, package: str | None = None) -> ModuleType:
        module = original(name, package)
        if name == "concurrent.futures.thread":
            monkeypatch.setenv("EXECUTOR_READY", "yes")
        return module

    launcher = str(ROOT / "scripts/mutmut_launcher.py")
    monkeypatch.delenv("EXECUTOR_READY", raising=False)
    monkeypatch.setattr(importlib, "import_module", observe)
    monkeypatch.setattr(
        sys, "argv", [launcher, str(entry), "run", "--max-children", "2", "example.*"]
    )
    with pytest.raises(SystemExit) as result:
        runpy.run_path(launcher, run_name="__main__")
    assert result.value.code == 17
