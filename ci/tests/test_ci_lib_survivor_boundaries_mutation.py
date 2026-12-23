# Copyright (c) 2026
"""
Pin two genuine survivors in the CI coverage-diff grouping helper.

``coverage_diff.group_findings`` reads two optional keys out of the raw
diff-cover report with an empty-mapping / empty-list default. The overnight
mutmut sweep reported both defaults as survivors: replacing the ``{}`` (for
``src_stats``) or ``[]`` (for ``violation_lines``) default with ``None`` still
let the suite pass, because no test fed a report where the key was *absent*.

When the key is absent, ``None`` is handed to ``object_value``/``array_value``,
which reject it with a ``TypeError`` -- so an empty diff-cover report must be
pinned to prove the defaults matter. Every other mutant re-measured on this
branch (the ``split(" ", 3)`` / ``split(None, 3)`` hunk header, the
``split("[", 1)`` / ``split("[")`` id strip, the ``deletion_only`` boolean, the
falsy ``current`` sentinel, the ``isinstance``-guarded ``specs`` default, and
the unused ``number_value`` context label) was verified equivalent and is
deliberately not pinned here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from monori.ci.lib.coverage_diff import group_findings

if TYPE_CHECKING:
    from monori.common import JsonValue


def test_group_findings_defaults_absent_src_stats_to_an_empty_mapping() -> None:
    """``raw.get("src_stats", {})`` (mutmut_7) must not default to ``None``."""
    assert group_findings({}) == []
    assert group_findings({"src_stats": {}}) == []


def test_group_findings_defaults_absent_violation_lines_to_an_empty_list() -> None:
    """``stats.get("violation_lines", [])`` (mutmut_28) must not default to ``None``."""
    entry: dict[str, JsonValue] = {"percent_covered": 100.0, "covered_lines": [1, 2, 3]}
    raw: dict[str, JsonValue] = {"src_stats": {"server/app/clean.py": entry}}
    assert group_findings(raw) == []
