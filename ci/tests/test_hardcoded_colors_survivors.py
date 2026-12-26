# Copyright (c) 2026
"""
Pin down hardcoded-color scanner offsets, span overlap, and quote parsing.
"""

from __future__ import annotations

from monori.ci.quality_graph.checks.hardcoded_colors import (
    Finding,
    scan_file,
)


def _tuples(findings: list[Finding]) -> list[tuple[int, int, str, str]]:
    return [(f.line, f.column, f.literal, f.format) for f in findings]


def test_hex_columns_use_absolute_line_offsets() -> None:
    findings = scan_file("a.css", "color: #fff; background: #000;", {1})
    assert _tuples(findings) == [
        (1, 7, "#fff", "HEX"),
        (1, 25, "#000", "HEX"),
    ]


def test_url_prefixed_hash_is_skipped_not_dropped() -> None:
    findings = scan_file("a.css", "background: url(#fff); color: #000;", {1})
    assert _tuples(findings) == [(1, 30, "#000", "HEX")]


def test_hex_at_line_start_is_still_detected() -> None:
    assert _tuples(scan_file("a.css", "#fff is white", {1})) == [(1, 0, "#fff", "HEX")]


def test_named_literal_requires_matching_quote_not_identifier_edge() -> None:
    findings = scan_file("a.py", "name = color;", {1})
    assert findings == []


def test_named_literal_after_semicolon_on_same_line() -> None:
    findings = scan_file("a.css", "a = 1; color: red;", {1})
    assert _tuples(findings) == [(1, 14, "red", "NAMED")]


def test_functional_line_columns_are_relative_offsets() -> None:
    findings = scan_file("a.css", "    color: rgba(1 2 3 / 4);", {1})
    assert _tuples(findings) == [(1, 11, "rgba(1 2 3 / 4)", "RGBA")]


def test_two_functions_on_one_line_are_both_reported() -> None:
    findings = scan_file("a.css", "a rgb(1 2 3); b rgba(1 2 3 / 4);", {1})
    assert _tuples(findings) == [
        (1, 2, "rgb(1 2 3)", "RGB"),
        (1, 16, "rgba(1 2 3 / 4)", "RGBA"),
    ]


def test_balanced_scan_ignores_paren_inside_double_quotes() -> None:
    findings = scan_file("a.css", 'color: rgb("a)b", 1);', {1})
    assert _tuples(findings) == [(1, 7, 'rgb("a)b", 1)', "RGB")]


def test_balanced_scan_ignores_paren_inside_single_quotes() -> None:
    findings = scan_file("a.css", "color: rgb('a)b', 1);", {1})
    assert _tuples(findings) == [(1, 7, "rgb('a)b', 1)", "RGB")]


def test_unbalanced_function_does_not_stop_later_functions() -> None:
    findings = scan_file("a.css", "rgb(1 2 3; color: rgb(0 0 0);", {1})
    assert _tuples(findings) == [(1, 18, "rgb(0 0 0)", "RGB")]


def test_variable_only_function_is_skipped_not_stopping_later_matches() -> None:
    findings = scan_file("a.css", "rgb(var(--x)); color: #000;", {1})
    assert _tuples(findings) == [(1, 22, "#000", "HEX")]


def test_hex_inside_function_is_not_duplicated_by_line_scan() -> None:
    findings = scan_file("a.css", "color: rgb(#fff, 0, 0);", {1})
    assert _tuples(findings) == [(1, 7, "rgb(#fff, 0, 0)", "RGB")]


def test_functional_line_column_offsets_only_show_on_non_first_lines() -> None:
    src = "header line\nnext line\n    color: rgba(1 2 3 / 4);\n"
    findings = scan_file("a.css", src, {1, 2, 3})
    assert _tuples(findings) == [(3, 11, "rgba(1 2 3 / 4)", "RGBA")]


def test_multiple_hex_across_lines_report_absolute_columns() -> None:
    src = "color: #fff;\nbackground: #000;\ncolor: #123456;"
    findings = scan_file("a.css", src, {1, 2, 3})
    assert _tuples(findings) == [
        (1, 7, "#fff", "HEX"),
        (2, 12, "#000", "HEX"),
        (3, 7, "#123456", "HEX"),
    ]


def test_hex_following_a_function_span_is_not_swallowed_by_overlap() -> None:
    findings = scan_file("a.css", "hdr\ncolor: rgba(1 2 3 / 4); url(#fff);", {1, 2})
    assert _tuples(findings) == [(2, 7, "rgba(1 2 3 / 4)", "RGBA")]


def test_hex_after_url_on_line_start_is_reported() -> None:
    findings = scan_file("a.css", "hdr\nbackground: url(#fff) #123456;", {1, 2})
    assert _tuples(findings) == [(2, 22, "#123456", "HEX")]


def test_hex_inside_url_on_line_start_is_skipped() -> None:
    findings = scan_file("a.css", "hdr\ncolor: #fff; url(#000);", {1, 2})
    assert _tuples(findings) == [(2, 7, "#fff", "HEX")]


def test_named_quoted_literal_is_detected() -> None:
    findings = scan_file("a.css", 'x = "red";', {1})
    assert _tuples(findings) == [(1, 5, "red", "NAMED")]


def test_named_quoted_single_quote_is_detected() -> None:
    findings = scan_file("a.css", "x = 'red';", {1})
    assert _tuples(findings) == [(1, 5, "red", "NAMED")]


def test_src_attribute_hash_is_skipped() -> None:
    findings = scan_file("a.svg", 'src="#fff"; data="#000";', {1})
    assert _tuples(findings) == [(1, 18, "#000", "HEX")]


def test_named_after_semicolon_uses_last_declaration_segment() -> None:
    findings = scan_file("a.css", "a = 0; color: red;", {1})
    assert _tuples(findings) == [(1, 14, "red", "NAMED")]
