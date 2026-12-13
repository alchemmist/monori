# Copyright (c) 2026
"""
Pin the compare growth filter and the CLI required-argument guardrails.

``compare`` decides which assets "grew" with a single ``>`` against a
missing-in-base default of ``0``, so a brand-new asset must surface even at one
byte; it then escalates the verdict through a rank tuple that has to match the
tiers ``tier`` emits. ``main`` marks every subcommand flag ``required``, so a
missing flag stops argparse before any file is opened. The existing suite only
walks the happy paths, leaving the boundary (``>=``), the missing-asset default,
the tier-rank spelling, and each required flag free to mutate into silent
misbehaviour.

In each CLI case the first ``argv`` element is argparse's program name, so the
subcommand and its flags start at the next token and no placeholder is needed.
"""

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

import pytest

from monori.ci.quality_graph.checks.bundle_measurement import Snapshot, compare, main


@contextmanager
def arguments(values: list[str]) -> Iterator[None]:
    """Temporarily replace command-line arguments."""
    previous = sys.argv
    sys.argv = values
    try:
        yield
    finally:
        sys.argv = previous


def _snapshot(assets: dict[str, int], initial: list[str]) -> Snapshot:
    return {
        "assets": {name: {"size": size, "gzip": size} for name, size in assets.items()},
        "initial": initial,
    }


def test_growth_excludes_assets_that_only_tie_with_base() -> None:
    """An asset unchanged from base must not be reported as growth (kills ``>=``)."""
    base = _snapshot({"assets/a.js": 100, "assets/b.js": 50}, ["assets/a.js"])
    current = _snapshot({"assets/a.js": 100, "assets/b.js": 50}, ["assets/a.js"])
    result = compare(base, current)
    growth = cast("list[dict[str, object]]", result["assetGrowth"])
    assert [item["asset"] for item in growth] == []


def test_growth_reports_a_one_byte_new_asset() -> None:
    """A new asset is measured against base 0, so a single byte still counts as growth."""
    base = _snapshot({"assets/a.js": 100}, ["assets/a.js"])
    current = _snapshot({"assets/a.js": 100, "assets/new.js": 1}, ["assets/a.js"])
    result = compare(base, current)
    growth = cast("list[dict[str, object]]", result["assetGrowth"])
    assert [(item["asset"], item["base"], item["delta"]) for item in growth] == [
        ("assets/new.js", 0, 1)
    ]


def test_growth_survives_an_asset_absent_from_base() -> None:
    """A missing base asset compares against 0 and never trips the missing-key lookup."""
    base = _snapshot({"assets/a.js": 100}, ["assets/a.js"])
    current = _snapshot({"assets/a.js": 100, "assets/new.js": 50}, ["assets/a.js"])
    result = compare(base, current)
    growth = cast("list[dict[str, object]]", result["assetGrowth"])
    assert [item["asset"] for item in growth] == ["assets/new.js"]


def test_verdict_escalates_to_significant_over_info() -> None:
    """A significant entry outranks an info entry, so the rank tuple must carry 'significant'."""
    base = _snapshot({"assets/a.js": 10_000, "assets/t.js": 10_000}, ["assets/a.js"])
    current = _snapshot({"assets/a.js": 10_100, "assets/t.js": 10_400}, ["assets/a.js"])
    result = compare(base, current)
    entries = cast("list[dict[str, object]]", result["entries"])
    assert [entry["tier"] for entry in entries] == ["info", "significant"]
    assert result["verdict"] == "significant"


def test_subcommand_is_required() -> None:
    """``bundle`` fills the subcommand slot as its dest value, so no subcommand is chosen."""
    with arguments(["bundle"]), pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2


def test_measure_requires_the_dist_flag(tmp_path: Path) -> None:
    """``main`` must stop argparse before ``snapshot`` ever sees a missing path."""
    argv = ["bundle", "measure", "--output", str(tmp_path / "out.json")]
    with arguments(argv), pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2


def test_measure_requires_the_output_flag(tmp_path: Path) -> None:
    """``main`` must stop argparse before the missing output path is used."""
    argv = ["bundle", "measure", "--dist", str(tmp_path)]
    with arguments(argv), pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2


@pytest.mark.parametrize(
    "omitted",
    ["--base", "--current", "--output", "--pr-number", "--head-sha"],
)
def test_compare_requires_every_flag(omitted: str, tmp_path: Path) -> None:
    """Dropping any required ``compare`` flag stops argparse (exit 2), not a stray error."""
    base = tmp_path / "base.json"
    current = tmp_path / "current.json"
    data: Snapshot = {"initial": [], "assets": {}}
    base.write_text(json.dumps(data))
    current.write_text(json.dumps(data))
    argv = [
        "bundle",
        "compare",
        "--base",
        str(base),
        "--current",
        str(current),
        "--output",
        str(tmp_path / "out.json"),
        "--pr-number",
        "7",
        "--head-sha",
        "sha",
    ]
    index = argv.index(omitted)
    trimmed = argv[:index] + argv[index + 2 :]
    with arguments(trimmed), pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
