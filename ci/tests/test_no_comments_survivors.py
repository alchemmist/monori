# Copyright (c) 2026
"""
Cover surviving mutation gaps in the inline-comment lint module.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path

import pytest

from monori.ci.lib.no_comments import main, python_files, violations

_SAVED_ROOT: list[tuple[list[logging.Handler], int]] = []


def _capture_root_logs() -> io.StringIO:
    _SAVED_ROOT.append((list(logging.root.handlers), logging.root.level))
    for handler in list(logging.root.handlers):
        logging.root.removeHandler(handler)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logging.root.addHandler(handler)
    logging.root.setLevel(logging.INFO)
    return stream


def _restore_root_logs() -> None:
    for handler in list(logging.root.handlers):
        logging.root.removeHandler(handler)
        if handler not in _SAVED_ROOT[-1][0]:
            handler.close()
    handlers, level = _SAVED_ROOT.pop()
    for handler in handlers:
        logging.root.addHandler(handler)
    logging.root.setLevel(level)


def test_python_files_excludes_venv_pycache_and_mutants(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "mutants").mkdir()
    clean = tmp_path / "clean.py"
    clean.write_text("value = 1\n", encoding="utf-8")
    (tmp_path / ".venv" / "lib.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__" / "cached.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "mutants" / "mutated.py").write_text("value = 1\n", encoding="utf-8")
    assert python_files(tmp_path) == [clean]


def test_violations_column_is_one_based_and_scans_past_allowed(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text("# Copyright (c) 2026\nother = 2  # prose\n", encoding="utf-8")
    found = violations(path)
    assert [item[0] for item in found] == [2]
    assert found[0][1] == 12
    assert found[0][2] == "# prose"


def test_main_reports_clean_roots_as_zero(tmp_path: Path) -> None:
    _capture_root_logs()
    (tmp_path / "clean.py").write_text("value = 1\n", encoding="utf-8")
    assert main([str(tmp_path)]) == 0


def test_main_reports_violation_message_with_path_line_column_text(
    tmp_path: Path,
) -> None:
    stream = _capture_root_logs()
    bad = tmp_path / "bad.py"
    bad.write_text("value = 1  # prose\n", encoding="utf-8")
    try:
        assert main([str(tmp_path)]) == 1
    finally:
        _restore_root_logs()
    output = stream.getvalue()
    assert output.strip() == f"{Path(bad)}:1:12: code comment is not allowed: # prose"


def test_main_requires_at_least_one_root() -> None:
    _capture_root_logs()
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
