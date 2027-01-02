# Copyright (c) 2026
"""Check XLSX expansion and worksheet geometry before openpyxl materializes cells."""

import os
import posixpath
import zlib
from dataclasses import dataclass, field
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from defusedxml.ElementTree import DefusedXMLParser, ParseError
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.utils.exceptions import CellCoordinatesException
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.xml.constants import (
    ARC_CONTENT_TYPES,
    ARC_WORKBOOK,
    COMMENTS_NS,
    CONTYPES_NS,
    PKG_REL_NS,
    REL_NS,
    SHEET_MAIN_NS,
    XLSM,
    XLSX,
    XLTM,
    XLTX,
)

from monori.server.app.workbook.sheet_values import WorkbookError


def workbook_limit(name: str, default: int) -> int:
    """Read a positive startup limit, never interpreting zero as unlimited."""
    key = f"MONORI_WORKBOOK_{name}"
    value = int(os.environ.get(key, default))
    if value < 1:
        msg = f"{key} must be positive"
        raise ValueError(msg)
    return value


MAX_ENTRIES = workbook_limit("MAX_ENTRIES", 512)
MAX_UNCOMPRESSED_BYTES = workbook_limit("MAX_UNCOMPRESSED_BYTES", 32 * 1024 * 1024)
MAX_SHEETS = workbook_limit("MAX_SHEETS", 64)
MAX_ROWS = workbook_limit("MAX_ROWS", 100_000)
MAX_CELLS = workbook_limit("MAX_CELLS", 500_000)


def _check(value: int, maximum: int, resource: str) -> None:
    if value > maximum:
        msg = f"workbook exceeds {maximum} {resource}"
        raise WorkbookError(msg)


@dataclass(slots=True)
class _Manifest:
    workbook: str | None = None

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        """Use package roles, not element names in unrelated metadata, to select parts."""
        if tag != f"{{{CONTYPES_NS}}}Override":
            return
        if attrs["ContentType"] in {XLSM, XLSX, XLTM, XLTX}:
            name = attrs["PartName"].removeprefix("/")
            _require_xml(name)
            if self.workbook is not None:
                msg = "multiple workbook parts"
                raise WorkbookError(msg)
            self.workbook = name


@dataclass(slots=True)
class _Workbook:
    sheet_ids: set[str] = field(default_factory=set)

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        """Collect only the spreadsheet's sheet declarations."""
        if tag != f"{{{SHEET_MAIN_NS}}}sheet":
            return
        sheet_id = attrs[f"{{{REL_NS}}}id"]
        if sheet_id in self.sheet_ids:
            msg = "workbook repeats a sheet relationship"
            raise WorkbookError(msg)
        self.sheet_ids.add(sheet_id)
        _check(len(self.sheet_ids), MAX_SHEETS, "sheets")


@dataclass(slots=True)
class _Totals:
    rows: int = 0
    cells: int = 0


@dataclass(slots=True)
class _Part:
    totals: _Totals
    comments: bool = False
    rows: int = 0
    cells: int = 0
    height: int = 0
    width: int = 0
    row: int = 0
    column: int = 0

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        """Count both stored elements and the rectangular grid the importer iterates."""
        if self.comments:
            if tag == f"{{{SHEET_MAIN_NS}}}comment":
                self._range(attrs["ref"])
        elif tag == f"{{{SHEET_MAIN_NS}}}row":
            self.rows += 1
            self.row = int(attrs["r"]) if "r" in attrs else self.row + 1
            self.column = 0
            self._include(self.row, 0)
        elif tag == f"{{{SHEET_MAIN_NS}}}c":
            self.cells += 1
            row, self.column = (
                coordinate_to_tuple(attrs["r"]) if attrs.get("r") else (self.row, self.column + 1)
            )
            self._include(row, self.column)
        elif tag in {f"{{{SHEET_MAIN_NS}}}mergeCell", f"{{{SHEET_MAIN_NS}}}hyperlink"}:
            self._range(attrs["ref"])

    def _range(self, ref: str) -> None:
        area = CellRange(ref)
        self.cells += (area.max_row - area.min_row + 1) * (area.max_col - area.min_col + 1)
        self._include(area.max_row, area.max_col)

    def _include(self, row: int, column: int) -> None:
        self.height = max(self.height, row, self.rows)
        self.width = max(self.width, column)
        _check(self.totals.rows + self.height, MAX_ROWS, "rows")
        _check(self.totals.cells + max(self.cells, self.height * self.width), MAX_CELLS, "cells")

    def finish_sheet(self) -> None:
        """Charge the worksheet and linked comments as a single grid."""
        self.totals.rows += self.height
        self.totals.cells += max(self.cells, self.height * self.width)


def _require_xml(name: str) -> None:
    if not name.lower().endswith(".xml"):
        msg = "workbook and sheet parts must be XML files"
        raise WorkbookError(msg)


@dataclass(slots=True)
class _Relationships:
    folder: str
    sheet_ids: set[str] | None = None
    parts: set[str] = field(default_factory=set)

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        """Follow workbook sheet IDs or worksheet comment links, as openpyxl does."""
        if tag != f"{{{PKG_REL_NS}}}Relationship":
            return
        if self.sheet_ids is None:
            if attrs.get("Type") != COMMENTS_NS:
                return
        elif attrs.get("Id") not in self.sheet_ids:
            return
        target = posixpath.normpath(posixpath.join(self.folder, attrs["Target"])).removeprefix("/")
        _require_xml(target)
        if target in self.parts:
            msg = "workbook repeats a sheet part"
            raise WorkbookError(msg)
        self.parts.add(target)


def _scan(
    archive: ZipFile, name: str, target: _Manifest | _Workbook | _Part | _Relationships
) -> None:
    parser = DefusedXMLParser(target=target, forbid_dtd=True)
    with archive.open(name) as part:
        while chunk := part.read(64 * 1024):
            parser.feed(chunk)
        parser.close()


def _inspect_sheet(archive: ZipFile, name: str, totals: _Totals) -> None:
    sheet = _Part(totals)
    _scan(archive, name, sheet)
    folder, filename = posixpath.split(name)
    rels = posixpath.join(folder, "_rels", f"{filename}.rels")
    if rels in archive.namelist():
        links = _Relationships(folder)
        _scan(archive, rels, links)
        sheet.comments = True
        for comments in links.parts:
            _scan(archive, comments, sheet)
    sheet.finish_sheet()


def _inspect(archive: ZipFile) -> None:
    entries = archive.infolist()
    _check(len(entries), MAX_ENTRIES, "archive entries")
    _check(sum(entry.file_size for entry in entries), MAX_UNCOMPRESSED_BYTES, "uncompressed bytes")
    if len(set(archive.namelist())) != len(entries):
        msg = "workbook has duplicate archive entries"
        raise WorkbookError(msg)
    for entry in entries:
        if entry.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
            msg = "unsupported workbook compression"
            raise WorkbookError(msg)

    manifest = _Manifest()
    _scan(archive, ARC_CONTENT_TYPES, manifest)
    workbook = _Workbook()
    workbook_name = manifest.workbook or ARC_WORKBOOK
    _scan(archive, workbook_name, workbook)
    folder, name = posixpath.split(workbook_name)
    targets = _Relationships(folder, workbook.sheet_ids)
    _scan(archive, posixpath.join(folder, "_rels", f"{name}.rels"), targets)
    if len(targets.parts) != len(workbook.sheet_ids):
        msg = "workbook is missing a sheet relationship"
        raise WorkbookError(msg)
    totals = _Totals()
    for sheet in targets.parts:
        _inspect_sheet(archive, sheet, totals)


def validate_workbook_archive(data: bytes) -> None:
    """Reject excessive or unreadable archives before invoking the workbook parser."""
    try:
        with ZipFile(BytesIO(data)) as archive:
            _inspect(archive)
    except (
        BadZipFile,
        ParseError,
        ValueError,
        LookupError,
        TypeError,
        RuntimeError,
        EOFError,
        zlib.error,
        CellCoordinatesException,
    ) as exc:
        msg = "not a readable .xlsx workbook"
        raise WorkbookError(msg) from exc
