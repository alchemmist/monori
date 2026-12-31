# Copyright (c) 2026
import asyncio
from io import BytesIO
from typing import override
from unittest.mock import Mock
from zipfile import ZIP_BZIP2, ZipFile

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl.xml.constants import (
    COMMENTS_NS,
    COMMENTS_TYPE,
    CONTYPES_NS,
    PKG_REL_NS,
    REL_NS,
    SHEET_MAIN_NS,
    XLSX,
)

from monori.server.app.workbook import limits, upload
from monori.server.app.workbook.sheet_values import WorkbookError


def _worksheet(xml: str) -> str:
    return f'<worksheet xmlns="{SHEET_MAIN_NS}">{xml}</worksheet>'


def _archive(xml: str) -> bytes:
    buffer = BytesIO(_linked_book("b", "worksheets/b.xml"))
    with ZipFile(buffer, "a") as archive:
        archive.writestr("xl/worksheets/a.xml", _worksheet(xml))
        archive.writestr("xl/worksheets/b.xml", _worksheet(""))
    return buffer.getvalue()


def test_workbook_sparse_and_expanded_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_ROWS", 10)
    monkeypatch.setattr(limits, "MAX_CELLS", 20)
    limits.validate_workbook_archive(_archive('<row r="10"><c/><c/></row>'))
    for xml in (
        '<row r="10"><c r="C10"/></row>',
        '<row r="10"><c/><c/><c/></row>',
        '<mergeCell ref="A1:C10"/>',
        '<hyperlink ref="A1:C10"/>',
    ):
        with pytest.raises(WorkbookError, match="exceeds 20 cells"):
            limits.validate_workbook_archive(_archive(xml))
    with pytest.raises(WorkbookError, match="exceeds 10 rows"):
        limits.validate_workbook_archive(_archive('<row r="11"/>'))


def test_workbook_malformed_xml() -> None:
    for xml in ('<row r="invalid"/>', "<row>", '<c r="invalid"/>'):
        with pytest.raises(WorkbookError, match=r"^not a readable \.xlsx workbook$"):
            limits.validate_workbook_archive(_archive(xml))


def test_workbook_positive_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MONORI_WORKBOOK_MAX_ROWS", raising=False)
    assert limits.workbook_limit("MAX_ROWS", 10) == 10
    monkeypatch.setenv("MONORI_WORKBOOK_MAX_ROWS", "1")
    assert limits.workbook_limit("MAX_ROWS", 10) == 1
    monkeypatch.setenv("MONORI_WORKBOOK_MAX_ROWS", "0")
    with pytest.raises(ValueError, match="MONORI_WORKBOOK_MAX_ROWS must be positive"):
        limits.workbook_limit("MAX_ROWS", 10)


def test_workbook_read_stops_at_first_excess_byte(monkeypatch: pytest.MonkeyPatch) -> None:
    maximum = 70_000
    monkeypatch.setattr(upload, "MAX_FILE_BYTES", maximum)
    reads: list[int] = []

    class RecordingFile(BytesIO):
        @override
        def read(self, size: int | None = -1) -> bytes:
            assert size is not None
            reads.append(size)
            return super().read(size)

    with RecordingFile(bytes(maximum * 2)) as buffer:
        file = UploadFile(buffer)
        with pytest.raises(HTTPException) as error:
            asyncio.run(upload.read_workbook_upload(file))
        assert error.value.status_code == 413
        assert buffer.tell() == maximum + 1
        assert reads == [65536, maximum + 1 - 65536]


def _linked_book(second_id: str, second_target: str, manifest: str = "") -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", manifest or f'<Types xmlns="{CONTYPES_NS}"/>')
        archive.writestr(
            "xl/workbook.xml",
            f'<sheets xmlns="{SHEET_MAIN_NS}" xmlns:r="{REL_NS}">'
            '<sheet xmlns="urn:metadata"/>'
            f'<sheet r:id="a"/><sheet r:id="{second_id}"/></sheets>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{PKG_REL_NS}">'
            '<Relationship Id="other" Target="media/photo.png"/>'
            '<Relationship Id="a" Target="worksheets/a.xml"/>'
            f'<Relationship Id="b" Target="{second_target}"/></Relationships>',
        )
    return buffer.getvalue()


def test_workbook_sheet_references() -> None:
    with pytest.raises(WorkbookError, match=r"^workbook repeats a sheet relationship$"):
        limits.validate_workbook_archive(_linked_book("a", "worksheets/b.xml"))
    with pytest.raises(WorkbookError, match=r"^workbook repeats a sheet part$"):
        limits.validate_workbook_archive(_linked_book("b", "/xl/worksheets/a.xml"))
    with pytest.raises(WorkbookError, match=r"^workbook and sheet parts must be XML files$"):
        limits.validate_workbook_archive(_linked_book("b", "worksheets/b.bin"))


def test_workbook_ambiguous_or_unsupported_archive() -> None:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("book.xml", "<book/>")
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("book.xml", "<other/>")
    with pytest.raises(WorkbookError, match=r"^workbook has duplicate archive entries$"):
        limits.validate_workbook_archive(buffer.getvalue())
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_BZIP2) as archive:
        archive.writestr("book.xml", "<book/>")
    with pytest.raises(WorkbookError, match=r"^unsupported workbook compression$"):
        limits.validate_workbook_archive(buffer.getvalue())


def test_workbook_inclusive_archive_totals(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = BytesIO(_linked_book("b", "worksheets/b.xml"))
    with ZipFile(buffer, "a") as archive:
        archive.writestr("xl/worksheets/a.xml", _worksheet('<row><c r="C2"/></row>'))
        archive.writestr("xl/worksheets/b.xml", _worksheet("<row><c/><c/></row>"))
        expanded = sum(entry.file_size for entry in archive.infolist())
    for key, maximum, resource in (
        ("MAX_SHEETS", 2, "sheets"),
        ("MAX_ROWS", 3, "rows"),
        ("MAX_CELLS", 8, "cells"),
        ("MAX_ENTRIES", 5, "archive entries"),
        ("MAX_UNCOMPRESSED_BYTES", expanded, "uncompressed bytes"),
    ):
        monkeypatch.setattr(limits, key, maximum)
        limits.validate_workbook_archive(buffer.getvalue())
        with monkeypatch.context() as patch:
            patch.setattr(limits, key, maximum - 1)
            with pytest.raises(WorkbookError, match=f"^workbook exceeds {maximum - 1} {resource}$"):
                limits.validate_workbook_archive(buffer.getvalue())


def test_workbook_upload_slot_released_after_read_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload, "MAX_FILE_BYTES", 4)

    async def read(payload: bytes) -> bytes:
        with BytesIO(payload) as stream:
            parts = [data async for data in upload.workbook_upload(UploadFile(stream))]
        assert len(parts) == 1
        return parts[0]

    for payload, code, message in (
        (b"", 400, "empty upload"),
        (b"ABCDE", 413, "workbook exceeds 4 uploaded bytes"),
    ):
        with pytest.raises(HTTPException) as error:
            asyncio.run(read(payload))
        assert error.value.status_code == code
        assert error.value.detail == message
    assert asyncio.run(read(b"ABCD")) == b"ABCD"
    busy = Mock()
    busy.acquire.return_value = False
    monkeypatch.setattr(upload, "_SLOTS", busy)
    with pytest.raises(HTTPException) as unavailable:
        asyncio.run(read(b"ABCD"))
    assert unavailable.value.status_code == 503
    assert unavailable.value.detail == "workbook import busy; retry later"
    busy.acquire.assert_called_once_with(blocking=False)
    busy.release.assert_not_called()


def test_workbook_manifest_and_dtd() -> None:
    def package(manifest: str) -> bytes:
        buffer = BytesIO(_linked_book("b", "/xl/worksheets/b.xml", manifest))
        with ZipFile(buffer, "a") as archive:
            archive.writestr(
                "xl/worksheets/a.xml", _worksheet('<row xmlns="urn:other" r="200000"/>')
            )
            archive.writestr("xl/worksheets/b.xml", _worksheet(""))
        return buffer.getvalue()

    content_types = (
        f'<Types xmlns="{CONTYPES_NS}">'
        f'<Override xmlns="urn:custom" ContentType="{XLSX}" PartName="foreign.bin"/>'
        '<Override ContentType="image/png" PartName="/xl/media/logo.png"/>'
        f'<Override ContentType="{XLSX}" PartName="/xl/workbook.xml"/></Types>'
    )
    limits.validate_workbook_archive(package(content_types))
    for name in ("/xl/workbook.xml", "other.xml"):
        duplicate = content_types.replace("urn:custom", CONTYPES_NS).replace("foreign.bin", name)
        with pytest.raises(WorkbookError, match=r"^multiple workbook parts$"):
            limits.validate_workbook_archive(package(duplicate))
    with pytest.raises(WorkbookError, match=r"^workbook and sheet parts must be XML files$"):
        limits.validate_workbook_archive(package(content_types.replace("workbook.xml", "book.bin")))
    with pytest.raises(WorkbookError, match=r"^not a readable \.xlsx workbook$"):
        limits.validate_workbook_archive(package("<!DOCTYPE Types>" + content_types))


def test_workbook_stored_and_expanded_cell_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    ranges = _archive(
        '<dimension ref="A1:Z50"/><row><c r="A1"/><c r="B1"/></row>'
        '<mergeCell ref="A1:B2"/><hyperlink ref="A1:B2"/>'
    )
    monkeypatch.setattr(limits, "MAX_CELLS", 10)
    limits.validate_workbook_archive(ranges)
    monkeypatch.setattr(limits, "MAX_CELLS", 9)
    with pytest.raises(WorkbookError, match=r"^workbook exceeds 9 cells$"):
        limits.validate_workbook_archive(ranges)
    repeated = _archive("<row>" + '<c r="A1"/>' * 10 + "</row>")
    with pytest.raises(WorkbookError, match=r"^workbook exceeds 9 cells$"):
        limits.validate_workbook_archive(repeated)


def test_workbook_row_span_and_stored_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_ROWS", 3)
    for rows in ('<row r="1"/>' * 4, '<row r="3"/><row/>'):
        with pytest.raises(WorkbookError, match=r"^workbook exceeds 3 rows$"):
            limits.validate_workbook_archive(_archive(rows))
    monkeypatch.setattr(limits, "MAX_CELLS", 5)
    with pytest.raises(WorkbookError, match=r"^workbook exceeds 5 cells$"):
        limits.validate_workbook_archive(_archive('<row r="3"/><row r="1"><c r="B1"/></row>'))


def test_workbook_missing_sheet_relationship() -> None:
    with pytest.raises(WorkbookError, match=r"^workbook is missing a sheet relationship$"):
        limits.validate_workbook_archive(_linked_book("missing", "worksheets/b.xml"))
    with pytest.raises(WorkbookError, match=r"^not a readable \.xlsx workbook$"):
        limits.validate_workbook_archive(_linked_book("b", "worksheets/missing.xml"))


def test_workbook_comment_part_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = (
        f'<Types xmlns="{CONTYPES_NS}">'
        f'<Override ContentType="{COMMENTS_TYPE}" PartName="/xl/orphan.xml"/></Types>'
    )
    buffer = BytesIO(_linked_book("b", "worksheets/b.xml", manifest))
    with ZipFile(buffer, "a") as archive:
        archive.writestr("xl/worksheets/a.xml", _worksheet('<row><c r="C1"/></row>'))
        archive.writestr("xl/worksheets/b.xml", _worksheet('<row><c r="A1"/></row>'))
        archive.writestr(
            "xl/worksheets/_rels/a.xml.rels",
            f'<Relationships xmlns="{PKG_REL_NS}">'
            '<Relationship Id="image" Type="image" Target="../image.png"/>'
            f'<Relationship Id="comment" Type="{COMMENTS_NS}" Target="../comments.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/orphan.xml",
            f'<comments xmlns="{SHEET_MAIN_NS}"><comment ref="Z20000"/></comments>',
        )
        archive.writestr(
            "xl/comments.xml",
            f'<comments xmlns="{SHEET_MAIN_NS}"><row r="1000000"/><comment ref="A3"/></comments>',
        )
    monkeypatch.setattr(limits, "MAX_CELLS", 10)
    limits.validate_workbook_archive(buffer.getvalue())
    monkeypatch.setattr(limits, "MAX_CELLS", 9)
    with pytest.raises(WorkbookError, match=r"^workbook exceeds 9 cells$"):
        limits.validate_workbook_archive(buffer.getvalue())


def test_workbook_relationships_only_required_for_workbook_part() -> None:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{CONTYPES_NS}">'
            f'<Override ContentType="{XLSX}" PartName="/nested/sheets/book.xml"/></Types>',
        )
        archive.writestr(
            "nested/sheets/book.xml",
            f'<workbook xmlns="{SHEET_MAIN_NS}" xmlns:r="{REL_NS}">'
            '<sheets><sheet r:id="main"/></sheets></workbook>',
        )
        archive.writestr("sheets/data.xml", _worksheet("<row><c/></row>"))
    with pytest.raises(WorkbookError, match=r"^not a readable \.xlsx workbook$"):
        limits.validate_workbook_archive(buffer.getvalue())
    with ZipFile(buffer, "a") as archive:
        archive.writestr(
            "nested/sheets/_rels/book.xml.rels",
            f'<Relationships xmlns="{PKG_REL_NS}">'
            '<Relationship Id="main" Target="/sheets/data.xml"/></Relationships>',
        )
    limits.validate_workbook_archive(buffer.getvalue())


def test_workbook_sparse_migration_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _archive('<row r="20000"><c r="AD20000"/></row>')
    monkeypatch.setattr(limits, "MAX_CELLS", 500_000)
    with pytest.raises(WorkbookError, match=r"^workbook exceeds 500000 cells$"):
        limits.validate_workbook_archive(data)
    monkeypatch.setattr(limits, "MAX_CELLS", 600_000)
    limits.validate_workbook_archive(data)
