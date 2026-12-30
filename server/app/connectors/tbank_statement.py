# Copyright (c) 2026
"""
Decode and validate complete T-Bank CSV exports.
"""

import csv
import io
import logging
import re
from collections import Counter
from datetime import date
from typing import Never

from monori.server.app.connectors.base import (
    PublicConnectorError,
    SyncRow,
)
from monori.server.app.connectors.diagnostics import Journey, Stage, log
from monori.server.app.connectors.periods import PullPlan, SyncBatch
from monori.server.app.importer import (
    HEADER_ALIASES,
    HEADER_FIRST_CELLS,
    MIN_STATEMENT_COLUMNS,
    ImportRow,
    ParseError,
    masked_card,
    parse_statement,
)

STATEMENT_INVALID = "The TBank statement could not be parsed. The export format may have changed."
STATEMENT_EMPTY = "TBank returned an empty statement. Check the selected account and export period."


def decode_statement(raw: bytes) -> str:
    """Decode a bank statement without masking an encoding mismatch."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:256]:
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251")


def statement_header(text: str) -> tuple[str, ...]:
    """
    Return normalized statement columns when the first row looks like a header.
    """
    first = next((line for line in text.splitlines() if line.strip()), "")
    delim = "\t" if "\t" in first else ";" if ";" in first else ","
    fields = tuple(" ".join(field.split()) for field in next(csv.reader([first], delimiter=delim)))
    lowered = " ".join(fields).lower()
    markers = ("date", "дата", "operation", "операц")
    return fields if any(marker in lowered for marker in markers) else ()


def _invalid_csv(journey: Journey, stage: Stage) -> Never:
    journey.mark(stage)
    raise PublicConnectorError(STATEMENT_INVALID)


def _column_name(raw: str) -> str:
    name = " ".join(raw.strip().lstrip("\ufeff").lower().split())
    aliases = {
        "transaction date": "operation date",
        "transaction date and time": "operation date",
        "operation date and time": "operation date",
        "дата и время операции": "дата операции",
        "transaction amount": "operation amount",
        "transaction status": "status",
        "transaction description": "description",
        "статус операции": "статус",
        "описание операции": "описание",
    }
    return aliases.get(name, name)


def _check_columns(header: list[str], journey: Journey) -> int:
    fields = [HEADER_ALIASES.get(column) for column in header]
    if not any(fields):
        _invalid_csv(journey, "csv_header")
    required: dict[str, Stage] = {
        "op_date": "csv_date",
        "op_amount": "csv_amount",
        "description": "csv_description",
        "status": "csv_status",
    }
    for name, stage in required.items():
        if fields.count(name) != 1:
            _invalid_csv(journey, stage)
    if len(header) < MIN_STATEMENT_COLUMNS:
        _invalid_csv(journey, "csv_short")
    return fields.index("op_date")


def _validate_export(text: str, journey: Journey, *, legacy: bool) -> tuple[str, str | None]:
    """Validate complete CSV records before passing them to the line-oriented importer."""
    source = io.StringIO(text, newline="")
    delimiter, header = _header(source, journey)
    fields = {HEADER_ALIASES.get(name) for name in header}
    if legacy and not {"op_date", "op_amount"} <= fields:
        if {"op_date", "amount"} <= fields:
            columns = " | ".join(statement_header(text))
            message = f"{STATEMENT_INVALID} Columns: {columns}."
            raise PublicConnectorError(message)
        return text, None
    index = _check_columns(header, journey)
    header.insert(0, header.pop(index))

    return _rewrite_csv(source, journey, header, index, delimiter)


def _parse_export(
    text: str, journey: Journey, *, legacy: bool
) -> tuple[list[ImportRow], list[ParseError]]:
    try:
        normalized, delimiter = _validate_export(text, journey, legacy=legacy)
    except csv.Error:
        _invalid_csv(journey, "csv_quoting")
    try:
        return parse_statement(normalized, delimiter=delimiter)
    except (ValueError, OverflowError):
        _invalid_csv(journey, "csv_value")


def _range_statement(text: str, plan: PullPlan, journey: Journey) -> SyncBatch:
    """Filter dates without claiming that the CSV was not clipped."""
    rows, errors = _parse_export(text, journey, legacy=False)
    if errors:
        _invalid_csv(journey, "csv_value")
    selected = tuple(
        row.to_sync_dict()
        for row in rows
        if plan.period.contains(date.fromisoformat(row.date[:10]))
    )
    log.info(
        "bank_sync bank=tbank stage=statement_filter parsed=%d selected=%d",
        len(rows),
        len(selected),
    )
    if len(selected) != len(rows):
        logging.getLogger(__name__).warning("T-Bank returned rows outside the requested period")
    return SyncBatch(window=plan.period, rows=selected)


def _attach_statement_links(rows: tuple[SyncRow, ...], details: tuple[SyncRow, ...]) -> None:
    """Use only one-to-one matches. Never append a partial feed to the statement."""

    def key(row: SyncRow) -> tuple[str, int, str, str]:
        return (
            row.date,
            row.amount,
            row.currency or "RUB",
            " ".join(row.description.casefold().split()),
        )

    counts = Counter(map(key, rows))
    counts_feed = Counter(map(key, details))
    links = {key(row): row for row in details if row.bank_operation and counts_feed[key(row)] == 1}
    for row in rows:
        detail = links.get(key(row))
        if detail is None or counts[key(row)] != 1:
            continue
        _apply_link(row, detail)


def _header(source: io.StringIO, journey: Journey) -> tuple[str, list[str]]:

    lines = (line for line in source if line.strip())
    first = next(lines, "")
    if re.fullmatch(r"sep=[;,]", first.strip(), re.IGNORECASE):
        first = next(lines, "")
    if not first.strip():
        _invalid_csv(journey, "csv_empty")
    delimiter = next((char for char in first if char in "\t;,"), ",")
    header = [
        _column_name(part)
        for part in next(csv.reader([first.strip()], delimiter=delimiter, strict=True))
    ]

    return delimiter, header


def _rewrite_csv(
    source: io.StringIO, journey: Journey, header: list[str], index: int, delimiter: str
) -> tuple[str, str]:
    normalized = io.StringIO()
    writer = csv.writer(normalized, delimiter=delimiter)
    writer.writerow(header)

    for row in csv.reader(source, delimiter=delimiter, strict=True):
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        if len(row) != len(header):
            _invalid_csv(journey, "csv_width")
        row.insert(0, row.pop(index))
        if _column_name(row[0]) in HEADER_FIRST_CELLS:
            _invalid_csv(journey, "csv_repeated")
        writer.writerow(" ".join(value.splitlines()) for value in row)
    return normalized.getvalue(), delimiter


def _apply_link(row: SyncRow, detail: SyncRow) -> None:

    card = masked_card(detail.card)
    if card and masked_card(row.card) not in ("", card):
        return
    if detail.mcc and row.mcc and detail.mcc != row.mcc:
        return
    row.bank_operation = detail.bank_operation


def _legacy_rows(text: str, journey: Journey, details: tuple[SyncRow, ...]) -> list[SyncRow]:

    rows, errors = _parse_export(text, journey, legacy=True)
    if errors:
        reasons = ", ".join(
            f"{reason}: {count}" for reason, count in Counter(e.error for e in errors).items()
        )
        header = statement_header(text)
        columns = f" Columns: {' | '.join(header)}." if header else ""
        message = f"{STATEMENT_INVALID} Invalid rows: {len(errors)} ({reasons}).{columns}"
        raise PublicConnectorError(message)
    if not rows:
        raise PublicConnectorError(STATEMENT_EMPTY)
    result = [row.to_sync_dict() for row in rows]
    if details:
        _attach_statement_links(tuple(result), details)
    return result
