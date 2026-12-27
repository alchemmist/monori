# Copyright (c) 2026
"""Define imports request and response contracts."""

from fastapi import HTTPException
from pydantic import ConfigDict, Field
from pydantic.dataclasses import dataclass as pydantic_dataclass

from monori.server.app.card_routing import CardRoutes
from monori.server.app.importer import (
    ImportRow,
)
from monori.server.app.value_types import Money, TransactionDate


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class ImportBody:
    """Represent ImportBody."""

    text: str
    account_id: int | None = Field(default=None, alias="accountId")


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class CommitRow:
    """Represent CommitRow."""

    date: TransactionDate
    amount: Money
    description: str = ""
    bank_category: str = Field(default="", alias="bankCategory")
    currency: str = Field(default="", pattern="^([A-Z]{3})?$")
    card: str = ""
    mcc: str = ""
    account_id: int | None = Field(default=None, alias="accountId")
    category_id: int | None = Field(default=None, alias="categoryId")
    predicted_category_id: int | None = Field(default=None, alias="predictedCategoryId")
    category_manual: bool = Field(default=False, alias="categoryManual")
    duplicate: bool | None = None
    comment: str | None = None

    @property
    def automatic(self) -> bool:
        """Treat direct imports and edited categories (including explicit null) as manual."""
        return (
            self.comment is not None
            and not self.category_manual
            and self.category_id == self.predicted_category_id
        )

    def to_import(self, routes: CardRoutes, account_id: int | None) -> ImportRow:
        """Use only an active destination with the right denomination."""
        if account_id is not None:
            if account_id not in routes.currencies:
                raise HTTPException(400, "unknown account")
            if not routes.compatible(account_id, self.currency):
                raise HTTPException(400, "transaction currency does not match account")
        return ImportRow(
            date=self.date,
            amount=self.amount,
            description=self.description,
            bank_category=self.bank_category,
            mcc=self.mcc,
            card=self.card,
            currency=self.currency,
            account_id=account_id,
            category_id=self.category_id,
        )


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class CommitBody:
    """Represent CommitBody."""

    rows: list[CommitRow]
    account_id: int | None = Field(default=None, alias="accountId")


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class DuplicateBody:
    """Represent DuplicateBody."""

    rows: list[CommitRow]


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class ImportRowResponse:
    """Represent ImportRowResponse."""

    date: str
    amount: int
    description: str
    bank_category: str
    mcc: str
    card: str
    currency: str
    duplicate: bool
    hash: str
    comment: str
    predicted_category_id: int | None = Field(
        serialization_alias="predictedCategoryId", validation_alias="predictedCategoryId"
    )
    account_id: int | None = Field(
        default=None, serialization_alias="accountId", validation_alias="accountId"
    )
    category_id: int | None = Field(
        default=None, serialization_alias="categoryId", validation_alias="categoryId"
    )


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class ParseErrorResponse:
    """Represent ParseErrorResponse."""

    line: int
    error: str
    raw: str


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class ImportPreviewResponse:
    """Represent ImportPreviewResponse."""

    rows: list[ImportRowResponse]
    errors: list[ParseErrorResponse]


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class ImportPrediction:
    """Automatic action for the currently selected destination."""

    comment: str
    category_id: int | None = Field(serialization_alias="categoryId", validation_alias="categoryId")


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class DuplicatesResponse:
    """Represent DuplicatesResponse."""

    duplicates: list[bool]
    predictions: list[ImportPrediction]


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class ImportCommitResponse:
    """Represent ImportCommitResponse."""

    inserted: int
    skipped: int
    transfers_merged: int = Field(
        serialization_alias="transfersMerged", validation_alias="transfersMerged"
    )
    transfers_suggested: int = Field(
        serialization_alias="transfersSuggested", validation_alias="transfersSuggested"
    )


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class WorkbookAccountSlotResponse:
    """Represent WorkbookAccountSlotResponse."""

    key: str
    marker: str
    currency: str
    transactions: int


@pydantic_dataclass(config=ConfigDict(extra="forbid"))
class WorkbookParseErrorResponse:
    """Represent WorkbookParseErrorResponse."""

    row: int
    error: str


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class WorkbookPreviewResponse:
    """Represent WorkbookPreviewResponse."""

    groups: int
    categories: int
    transactions: int
    warnings: list[str]
    errors: list[WorkbookParseErrorResponse]
    transactions_by_year: dict[str, int] = Field(
        serialization_alias="transactionsByYear", validation_alias="transactionsByYear"
    )
    budget_cells: int = Field(serialization_alias="budgetCells", validation_alias="budgetCells")
    account_slots: list[WorkbookAccountSlotResponse] = Field(
        serialization_alias="accountSlots", validation_alias="accountSlots"
    )
    budget_conflicts: int = Field(
        serialization_alias="budgetConflicts", validation_alias="budgetConflicts", default=0
    )


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class WorkbookBatchResponse:
    """Represent WorkbookBatchResponse."""

    inserted: int
    account_id: int = Field(serialization_alias="accountId", validation_alias="accountId")
    batch_id: int = Field(serialization_alias="batchId", validation_alias="batchId")


@pydantic_dataclass(config=ConfigDict(populate_by_name=True))
class WorkbookCommitResponse:
    """Represent WorkbookCommitResponse."""

    inserted: int
    skipped: int
    batches: list[WorkbookBatchResponse]
    warnings: list[str]
    errors: list[WorkbookParseErrorResponse]
    groups_created: int = Field(
        serialization_alias="groupsCreated", validation_alias="groupsCreated"
    )
    categories_created: int = Field(
        serialization_alias="categoriesCreated", validation_alias="categoriesCreated"
    )
    budgets_written: int = Field(
        serialization_alias="budgetsWritten", validation_alias="budgetsWritten"
    )
    budgets_skipped: int = Field(
        serialization_alias="budgetsSkipped", validation_alias="budgetsSkipped"
    )
    card_tails_bound: int = Field(
        serialization_alias="cardTailsBound", validation_alias="cardTailsBound"
    )
