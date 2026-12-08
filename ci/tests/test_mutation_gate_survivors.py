# Copyright (c) 2026
"""
Pin the operator-facing banner rows and the self-configured log sink.

The existing mutation_gate suite pins the score and every data row, but leaves
two things unconstrained: the two table banner rows emitted before the counts,
and the fact that ``main`` installs its own INFO sink when no caller has
configured logging. Both survived mutation testing, so a regression could strip
the banner or drop the ``level`` argument to ``logging.basicConfig`` and the
CLI would silently stop printing its own result.

Each test pins one behaviour through observable side effects (captured log
records, stderr output) rather than asserting on the call signature.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from monori.ci.lib import mutation_gate

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_summary_prints_two_banner_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Emit the table title and the column header before any counts appear.

    The banner text is the only cue operators use to identify the summary in a
    long CI log; stripping it, changing its case, or wrapping it in markers
    would break that cue, so pin both rows verbatim.
    """
    stats = tmp_path / "stats.json"
    stats.write_text(json.dumps({"killed": 1}))
    monkeypatch.setattr("sys.argv", ["mutation-gate", str(stats), "100"])

    with caplog.at_level(logging.INFO, logger=mutation_gate.__name__):
        assert mutation_gate.main() == 0

    gate_records = [r for r in caplog.records if r.name == mutation_gate.__name__]
    messages = [" ".join(r.getMessage().split()) for r in gate_records]
    assert messages[:3] == [
        "── Python mutation summary ─────────────────────────",
        "status count included in gate",
        "killed 1 yes",
    ]


def test_main_installs_its_own_info_sink_when_logging_is_unconfigured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    Display the verdict via a root INFO sink even when no caller configured it.

    ``main`` must call ``logging.basicConfig`` with ``level=INFO`` and a plain
    message format. Mutating the level or dropping it while the root logger is
    still at WARNING would silence the operator-facing output entirely.
    """
    stats = tmp_path / "stats.json"
    stats.write_text(json.dumps({"killed": 1}))
    monkeypatch.setattr("sys.argv", ["mutation-gate", str(stats), "100"])
    monkeypatch.setattr(logging.root, "handlers", [])
    monkeypatch.setattr(logging.root, "level", logging.WARNING)

    assert mutation_gate.main() == 0
    assert logging.root.level == logging.INFO
    captured = capsys.readouterr()
    assert "── Python mutation summary ─────────────────────────" in captured.err
    assert "killed" in captured.err
    assert "yes" in captured.err
