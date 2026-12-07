# Copyright (c) 2026
"""
Cover surviving mutation gaps in the Unix-timestamp source scanner.
"""

from __future__ import annotations

from monori.ci.lib.time_bombs import parse_added_lines, scan_patch

SECONDS = "17000" + "00000"


def test_parser_resets_state_only_on_diff_header_and_tracks_context_lines() -> None:
    patch = (
        "diff --git a/pkg/mod.py b/pkg/mod.py\n"
        "--- a/pkg/mod.py\n"
        "+++ b/pkg/mod.py\n"
        "@@ -10,4 +20,4 @@\n"
        " context one\n"
        "+added first\n"
        "-removed\n"
        " context two\n"
        "+added second\n"
    )
    assert parse_added_lines(patch) == (
        ("pkg/mod.py", 21, "added first"),
        ("pkg/mod.py", 23, "added second"),
    )


def test_parser_skips_no_newline_marker_without_shifting_numbers() -> None:
    patch = (
        "diff --git a/pkg/mod.py b/pkg/mod.py\n"
        "--- a/pkg/mod.py\n"
        "+++ b/pkg/mod.py\n"
        "@@ -1,2 +30,2 @@\n"
        "+first\n"
        "\\ No newline at end of file\n"
    )
    assert parse_added_lines(patch) == (("pkg/mod.py", 30, "first"),)


def test_parser_ignores_added_lines_without_hunk_or_path() -> None:
    hunk_only = f"diff --git a/pkg/mod.py b/pkg/mod.py\n@@ -1 +10 @@\n+value = {SECONDS}\n"
    assert parse_added_lines(hunk_only) == ()

    added_before_hunk = (
        "diff --git a/pkg/mod.py b/pkg/mod.py\n"
        "--- a/pkg/mod.py\n"
        "+++ b/pkg/mod.py\n"
        "+early\n"
        "@@ -1 +40 @@\n"
        "+late\n"
    )
    assert parse_added_lines(added_before_hunk) == (("pkg/mod.py", 40, "late"),)


def test_parser_rejects_ineligible_paths_on_both_marker_orders() -> None:
    header_first = (
        "diff --git a/docs/readme.md b/docs/readme.md\n"
        "--- a/docs/readme.md\n"
        "+++ b/docs/readme.md\n"
        "@@ -1 +1 @@\n"
        f"+value = {SECONDS}\n"
    )
    assert scan_patch(header_first) == ()

    hunk_first = (
        "diff --git a/docs/readme.md b/docs/readme.md\n"
        "@@ -1 +5 @@\n"
        "+++ b/docs/readme.md\n"
        f"+value = {SECONDS}\n"
    )
    assert scan_patch(hunk_first) == ()
