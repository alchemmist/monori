# Copyright (c) 2026
from monori.server.app.importer import ImportRow


def test_import_row_to_ingest_dict_keeps_scalar_types_exact() -> None:
    row = ImportRow(
        date="2026-01-01",
        amount=-5000,
        description="Lenta",
        bank_category="Supermarkets",
        mcc="5411",
        card="*1234",
        category_id=7,
    )
    ingest = row.to_ingest_dict()
    assert ingest["amount"] == -5000
    assert type(ingest["amount"]) is int
    assert type(ingest["category_id"]) is int
    assert type(ingest["date"]) is str
    assert type(ingest["description"]) is str
    assert type(ingest["bank_category"]) is str
    assert type(ingest["mcc"]) is str


def test_import_row_to_ingest_dict_keeps_category_id_unset_as_none() -> None:
    row = ImportRow(
        date="2026-01-01",
        amount=-5000,
        description="Lenta",
        bank_category="Supermarkets",
        mcc="5411",
        card="*1234",
    )
    assert row.to_ingest_dict()["category_id"] is None
