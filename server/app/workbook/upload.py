# Copyright (c) 2026
"""Shared upload admission for workbook preview and commit."""

from collections.abc import AsyncIterator
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import File, HTTPException, UploadFile

from monori.server.app.workbook.limits import workbook_limit

MAX_FILE_BYTES = workbook_limit("MAX_FILE_BYTES", 8 * 1024 * 1024)
MAX_REQUEST_BYTES = MAX_FILE_BYTES + 1024 * 1024
_SLOTS = BoundedSemaphore(workbook_limit("CONCURRENCY", 2))


async def workbook_upload(file: Annotated[UploadFile, File()]) -> AsyncIterator[bytes]:
    """Hold a worker slot from the first file read through parsing and application."""
    if not _SLOTS.acquire(blocking=False):
        raise HTTPException(503, "workbook import busy; retry later")
    try:
        yield await read_workbook_upload(file)
    finally:
        _SLOTS.release()


async def read_workbook_upload(file: UploadFile) -> bytes:
    """Stop reading at the first byte beyond the compressed file limit."""
    data = bytearray()
    while chunk := await file.read(min(64 * 1024, MAX_FILE_BYTES + 1 - len(data))):
        data.extend(chunk)
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, f"workbook exceeds {MAX_FILE_BYTES} uploaded bytes")
    if not data:
        raise HTTPException(400, "empty upload")
    return bytes(data)
