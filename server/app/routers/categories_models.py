# Copyright (c) 2026
"""Define categories request and response contracts."""

from pydantic import ConfigDict, Field, model_validator
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.common import JsonValue
from monori.server.app.domain_types import GoalStatus

_CONFIG = ConfigDict(extra="forbid", populate_by_name=True)


@pydantic_dataclass(config=_CONFIG)
class CategoryBody:
    """Represent CategoryBody."""

    name: str
    group_id: int = Field(alias="groupId")
    keywords: str = ""
    goal_target: int | None = Field(default=None, alias="goalTarget")
    goal_target_date: str | None = Field(default=None, alias="goalTargetDate")


@pydantic_dataclass(config=_CONFIG)
class CategoryPatch:
    """Represent CategoryPatch."""

    name: str | None = None
    group_id: int | None = Field(default=None, alias="groupId")
    keywords: str | None = None
    archived: bool | None = None
    goal_target: int | None = Field(default=None, alias="goalTarget")
    goal_target_date: str | None = Field(default=None, alias="goalTargetDate")
    goal_status: GoalStatus | None = Field(default=None, alias="goalStatus")
    goal_target_provided: bool = Field(default=False, exclude=True, repr=False)
    goal_target_date_provided: bool = Field(default=False, exclude=True, repr=False)

    @model_validator(mode="before")
    @classmethod
    def record_presence(cls, values: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Handle record presence."""
        values["goal_target_provided"] = "goalTarget" in values or "goal_target" in values
        values["goal_target_date_provided"] = (
            "goalTargetDate" in values or "goal_target_date" in values
        )
        return values


@pydantic_dataclass(config=_CONFIG)
class ArchiveGoalBody:
    """Represent ArchiveGoalBody."""


@pydantic_dataclass(config=_CONFIG)
class Reorder:
    """Represent Reorder."""

    ids: list[int]


@pydantic_dataclass(config=_CONFIG)
class MergeBody:
    """Represent MergeBody."""

    into: int


@pydantic_dataclass(config=_CONFIG)
class OkResponse:
    """Represent OkResponse."""

    ok: bool


@pydantic_dataclass(config=_CONFIG)
class HistoryRequest:
    """Without a preview token, this operation is read-only."""

    token: str | None = None
    overwrite: bool = False
    include_conflicts: bool = Field(default=False, alias="includeConflicts")


@pydantic_dataclass(config=_CONFIG)
class HistoryConflict:
    """One transaction also matched by other active rules."""

    id: int
    description: str
    categories: list[str]
    category_id: int | None = Field(serialization_alias="categoryId")


@pydantic_dataclass(config=_CONFIG)
class HistoryPreview:
    """Matching transactions grouped by current assignment."""

    token: str
    uncategorized: int
    other: int
    current: int
    conflicts: list[HistoryConflict]
