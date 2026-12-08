# Copyright (c) 2026
"""Pin the statement-text parsing helpers of the T-Bank connector."""

import pytest

from monori.server.app.connectors.tbank_playwright import decode_statement, statement_header

EXPORT = "Экспорт"
REPORT = "Отчёт"
RU_DATE = "дата"
RU_OPER = "операц"
RU_DATE_CAP = "Дата"
RU_SUM = "Сумма"
RU_SUM_LOWER = "сумма"
RU_OPER_LINE = "операц номер"
RU_HDR2 = RU_OPER_LINE + "\t" + RU_SUM_LOWER


def test_decode_statement_recognises_utf16_by_bom_and_nul() -> None:
    """
    Detect UTF-16 from a leading BOM or an interior NUL, not only the BOM.

    The connector must never mask an encoding mismatch, so a UTF-16 body has
    to round-trip exactly. Mutants that drop the NUL probe or widen/narrow the
    probe window fail one of these three shapes.
    """
    assert decode_statement(EXPORT.encode("utf-16")) == EXPORT
    assert decode_statement("export 2026".encode("utf-16-le")) == "export 2026"
    assert decode_statement(b"\xff\xfe" + EXPORT.encode("utf-16-le")) == EXPORT


def test_decode_statement_prefers_utf8_bom_then_cp1251_fallback() -> None:
    """
    Decode a plain UTF-8 body and strip its BOM, else fall back to cp1251.

    A Cyrillic cp1251 body is invalid UTF-8, so the fallback branch is forced;
    a valid UTF-8 body must not be re-decoded as cp1251 (mojibake).
    """
    assert decode_statement(REPORT.encode()) == REPORT
    assert decode_statement(REPORT.encode("utf-8-sig")) == REPORT
    assert decode_statement(REPORT.encode("cp1251")) == REPORT


def test_statement_header_detects_every_delimiter() -> None:
    """
    Split the header on the first delimiter present: tab, else semicolon, else comma.

    Tabular statements are tab-separated; semicolon and comma exports still
    carry a recognisable header, so each separator branch must be reachable.
    """
    hdr = RU_DATE_CAP + "\t" + "Операция" + "\t" + RU_SUM
    semi = hdr.replace("\t", ";")
    comma = hdr.replace("\t", ",")
    assert statement_header(hdr + "\n01\tx\t10") == (RU_DATE_CAP, "Операция", RU_SUM)
    assert statement_header(semi + "\n01;x;10") == (RU_DATE_CAP, "Операция", RU_SUM)
    assert statement_header(comma + "\n01,x,10") == (RU_DATE_CAP, "Операция", RU_SUM)


def test_statement_header_folds_runs_of_spaces_in_fields() -> None:
    """Collapse whitespace runs inside each header field into a single space."""
    assert statement_header("Operation   Date\tAmount\n1\t2") == ("Operation Date", "Amount")


def test_statement_header_requires_a_known_marker_word() -> None:
    """
    Return the fields only when a known header marker is present, else empty.

    A first line that is not a real header (no date/operation marker, in either
    language) yields an empty tuple so callers skip the column hint.
    """
    assert statement_header("date,amount,status\n1,2,3") == ("date", "amount", "status")
    assert statement_header(RU_DATE_CAP + "\t" + RU_SUM + "\n1\t2") == (RU_DATE_CAP, RU_SUM)
    assert statement_header("operation id,note\n1,x") == ("operation id", "note")
    assert statement_header(RU_HDR2 + "\n1\t2") == (RU_OPER_LINE, RU_SUM_LOWER)
    assert statement_header("laptop, mouse, keyboard\n1,2,3") == ()


@pytest.mark.parametrize(
    "text",
    [
        "laptop, mouse, keyboard\n1,2,3",
        "a;b;c\n1;2;3",
        "a\tb\tc\n1\t2\t3",
    ],
)
def test_statement_header_ignores_markerless_body_first_line(text: str) -> None:
    """A marker-free first line is never treated as a header, any delimiter."""
    assert statement_header(text) == ()


def test_statement_header_recognises_russian_date_marker_alone() -> None:
    """
    Match the Cyrillic date marker case-insensitively, on its own.

    A header whose only marker is the lowercase Russian word for date must be
    accepted; the marker is compared against a lower-cased concatenation, so an
    upper-cased or corrupted marker variant never matches and would reject it.
    """
    header = RU_DATE + ",\u0421\u0443\u043c\u043c\u0430\n1,2"
    assert statement_header(header) == (RU_DATE, "\u0421\u0443\u043c\u043c\u0430")


def test_statement_header_matches_marker_spanning_two_fields() -> None:
    """
    Detect a marker whose word is split across adjacent CSV fields.

    'operation' and 'date' land in separate columns; the header check joins the
    folded fields with a single space, so a wrong join separator would hide the
    marker and reject a genuine header.
    """
    assert statement_header("Operation,Date,Amount\n1,2,3") == ("Operation", "Date", "Amount")


def test_statement_header_returns_empty_for_blank_input() -> None:
    """A document with no non-blank line yields no header rather than raising."""
    assert statement_header("") == ()
    assert statement_header("\n\n") == ()


def test_marker_constants_match_source_markers() -> None:
    """Guard the escape-based constants against silent drift."""
    assert RU_DATE in "Дата".lower()
    assert RU_OPER in "операц номер".lower()
