# Copyright (c) 2026
"""Provide backend functionality."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.deps import begin_ledger_read, conn, snapshot
from monori.server.app.workbook.export import ExportError, workbook_bytes

router = APIRouter(prefix="/api/export", tags=["export"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/xlsx")
def export_xlsx(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> Response:
    """Handle export xlsx."""
    c = conn()
    try:
        begin_ledger_read(c, user.id)
        snap = snapshot(c, user.id)
    finally:
        c.close()
    try:
        payload = workbook_bytes(snap)
    except ExportError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(
        content=payload,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="monori-export.xlsx"'},
    )
