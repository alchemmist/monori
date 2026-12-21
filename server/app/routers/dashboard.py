# Copyright (c) 2026
"""Private, revisioned dashboard geometry."""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ConfigDict, Field, TypeAdapter, model_validator
from pydantic.dataclasses import dataclass as validated

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db_records import row_int, row_str
from monori.server.app.deps import conn

router = APIRouter(prefix="/api/dashboard/layout", tags=["dashboard"])
CONFIG = ConfigDict(extra="forbid", allow_inf_nan=False)
COLUMNS = 48
MAX_REVISION = 2**53 - 1


@validated(config=CONFIG)
class Widget:
    """Position in half steps of the original 48-column grid and fractional height units."""

    i: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9:_-]+$")
    x: float = Field(strict=True, ge=0, lt=COLUMNS, multiple_of=0.5)
    y: float = Field(strict=True, ge=0, le=100000)
    w: float = Field(strict=True, ge=1, le=COLUMNS, multiple_of=0.5)
    h: float = Field(strict=True, gt=0, le=10000)


@validated(config=CONFIG)
class Layout:
    """Revision zero represents an account without a saved layout."""

    revision: int = Field(strict=True, ge=0, le=MAX_REVISION)
    items: list[Widget] = Field(max_length=1000)

    @model_validator(mode="after")
    def validate_cards(self) -> "Layout":
        """Prevent ambiguous positions and cards outside the grid."""
        if len({item.i for item in self.items}) != len(self.items):
            msg = "Duplicate widget"
            raise ValueError(msg)
        if any(item.x + item.w > COLUMNS for item in self.items):
            msg = "Widget exceeds grid width"
            raise ValueError(msg)
        return self


def owner(user: Annotated[AuthenticatedUser, Depends(current_user)], owner_id: int) -> int:
    """Reject requests from tabs left open across an account switch."""
    if user.id != owner_id:
        raise HTTPException(403, "Account changed. Reload the dashboard.")
    return user.id


Owner = Annotated[int, Depends(owner)]
widgets = TypeAdapter(list[Widget])


@router.get("")
def read_layout(uid: Owner, response: Response) -> Layout:
    """Fetch both dashboard sections without loading the ledger."""
    response.headers["Cache-Control"] = "no-store"
    with closing(conn()) as db:
        row = db.execute(
            "SELECT revision, document FROM dashboard_layouts WHERE user_id = ?", (uid,)
        ).fetchone()
    if row is None:
        return Layout(0, [])
    return Layout(row_int(row, "revision"), widgets.validate_json(row_str(row, "document")))


@router.put("")
def save_layout(uid: Owner, body: Layout) -> Layout:
    """Compare and swap in one statement, including concurrent first saves."""
    if body.revision == MAX_REVISION:
        raise HTTPException(409, "Dashboard revision limit reached.")
    saved = Layout(body.revision + 1, body.items)
    document = widgets.dump_json(body.items).decode()
    with closing(conn()) as db:
        if body.revision == 0:
            result = db.execute(
                "INSERT INTO dashboard_layouts(user_id, revision, document) VALUES (?, 1, ?) "
                "ON CONFLICT(user_id) DO NOTHING",
                (uid, document),
            )
        else:
            result = db.execute(
                "UPDATE dashboard_layouts SET revision = revision + 1, document = ? "
                "WHERE user_id = ? AND revision = ?",
                (document, uid, body.revision),
            )
        if result.rowcount != 1:
            raise HTTPException(409, "Layout changed. Cancel to load the latest layout.")
        db.commit()
    return saved
