# Copyright (c) 2026
"""
Private first-run progress, not a financial write or form draft.
"""

import os
from contextlib import closing
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ConfigDict, Field, model_validator
from pydantic.dataclasses import dataclass as validated

from monori.server.app.auth import AuthenticatedUser, current_user
from monori.server.app.db_records import row_int
from monori.server.app.deps import conn

MAX_REVISION = 2**53 - 1
FINISHED = 6


def _owner(user: Annotated[AuthenticatedUser, Depends(current_user)], owner_id: int) -> int:
    if os.getenv("MONORI_ONBOARDING") != "1":
        raise HTTPException(409, "onboarding is disabled")
    if user.id != owner_id:
        raise HTTPException(403, "Account changed. Reload onboarding.")
    return user.id


Owner = Annotated[int, Depends(_owner)]
router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


@validated(config=ConfigDict(extra="forbid"))
class Progress:
    """
    Steps zero through five are screens; six means the user finished.
    """

    revision: int = Field(strict=True, ge=0, le=MAX_REVISION)
    step: int = Field(strict=True, ge=0, le=FINISHED)
    completed: bool = Field(strict=True)
    skipped: bool = Field(strict=True)

    @model_validator(mode="after")
    def validate_status(self) -> "Progress":
        """
        Keep a resume screen for a skipped wizard.
        """
        if self.completed != (self.step == FINISHED) or (self.completed and self.skipped):
            msg = "Completed progress requires step 6 and cannot be skipped"
            raise ValueError(msg)
        return self


@router.get("")
def read_progress(uid: Owner, response: Response) -> Progress:
    """
    Return untouched progress for an absent row without inferring first-run eligibility.
    """
    response.headers["Cache-Control"] = "no-store"
    with closing(conn()) as db:
        row = db.execute(
            "SELECT revision, step, completed, skipped FROM onboarding_progress WHERE user_id = ?",
            (uid,),
        ).fetchone()
    if row is None:
        return Progress(revision=0, step=0, completed=False, skipped=False)
    return Progress(
        revision=row_int(row, "revision"),
        step=row_int(row, "step"),
        completed=bool(row_int(row, "completed")),
        skipped=bool(row_int(row, "skipped")),
    )


@router.put("")
def save_progress(uid: Owner, body: Progress) -> Progress:
    """
    Reject stale first writes and edits atomically, including after a revisit.
    """
    if body.revision == MAX_REVISION:
        raise HTTPException(409, "Onboarding revision limit reached.")
    values = (body.step, int(body.completed), int(body.skipped))
    with closing(conn()) as db:
        if body.revision == 0:
            result = db.execute(
                "INSERT INTO onboarding_progress (user_id, revision, step, completed, skipped) "
                "VALUES (?, 1, ?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
                (uid, *values),
            )
        else:
            result = db.execute(
                "UPDATE onboarding_progress SET revision = revision + 1, step = ?, "
                "completed = ?, skipped = ? WHERE user_id = ? AND revision = ?",
                (*values, uid, body.revision),
            )
        if result.rowcount != 1:
            raise HTTPException(409, "Onboarding changed. Reload progress.")
        db.commit()
    return replace(body, revision=body.revision + 1)
