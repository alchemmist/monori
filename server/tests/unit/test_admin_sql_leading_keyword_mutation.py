# Copyright (c) 2026

from monori.server.app.routers.admin_sql import BLOB_PREVIEW, CELL_MAX_CHARS, cell, leading_keyword


def test_line_comment_directive_at_first_char_yields_empty() -> None:
    assert leading_keyword("--no newline here") == ""
    assert leading_keyword(" --no newline here") == ""


def test_line_comment_ending_exactly_at_first_char_skips_and_reads() -> None:
    assert leading_keyword("--x\nSELECT 1") == "SELECT"


def test_line_comment_search_is_anchored_at_comment_start() -> None:
    assert leading_keyword("-- a\n-- b\nDELETE FROM t") == "DELETE"


def test_block_comment_at_first_char_unterminated_yields_empty() -> None:
    assert leading_keyword("/*") == ""
    assert leading_keyword("   /*") == ""


def test_block_comment_terminator_at_first_char_skips_and_reads() -> None:
    assert leading_keyword("/**/SELECT 1") == "SELECT"


def test_block_comment_terminator_is_first_not_last() -> None:
    assert leading_keyword("/* skip */ /* keep */ SELECT 1") == "SELECT"


def test_block_comment_scan_start_offset_skips_the_opener() -> None:
    assert leading_keyword("/*/ SELECT 1") == ""
    assert leading_keyword("/**/ INSERT") == "INSERT"


def test_block_comment_advance_moves_past_two_char_terminator() -> None:
    assert leading_keyword("/**/DELETE") == "DELETE"
    assert leading_keyword("/**/ DELETE") == "DELETE"


def test_keyword_is_the_word_before_its_first_space_only() -> None:
    assert leading_keyword("SELECT    1") == "SELECT"
    assert leading_keyword("UPDATE   users SET") == "UPDATE"


def test_blob_at_exact_preview_boundary_is_not_marked_truncated() -> None:
    exact = cell(b"\xaa" * BLOB_PREVIEW)
    assert isinstance(exact, str)
    assert exact.endswith(f"' ({BLOB_PREVIEW} bytes)")
    assert "…" not in exact


def test_string_at_exact_max_chars_is_returned_verbatim() -> None:
    text = "z" * CELL_MAX_CHARS
    assert cell(text) == text


def test_truncated_string_reports_missing_char_count() -> None:
    text = "z" * (CELL_MAX_CHARS + 5)
    result = cell(text)
    assert isinstance(result, str)
    assert result.endswith("… (+5 chars)")
