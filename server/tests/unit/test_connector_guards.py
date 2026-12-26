# Copyright (c) 2026
"""Exercise defensive branches of the connector and matching primitives directly."""

import pytest

from monori.server.app.connectors.base import Connector, ConnectorInfo
from monori.server.app.connectors.fake import FakeConnector
from monori.server.app.importer import ImportRow
from monori.server.app.transfer_match import TransferMatchRow, _transfer_candidate


def test_connector_base_methods_are_abstract() -> None:
    connector = Connector({"phone": "+70000000000"})
    with pytest.raises(NotImplementedError):
        connector.sync()
    with pytest.raises(NotImplementedError):
        connector.resume_sync("0000")


def test_connector_info_unknown_attribute_is_an_attribute_error() -> None:
    info = ConnectorInfo(
        bank="fake",
        kind="fake",
        label="Fake",
        connection_params=[],
        account_params=[],
    )
    assert info.connectionParams == []
    with pytest.raises(AttributeError):
        _ = info.noParam


def test_fake_connector_resume_without_a_pending_login() -> None:
    connector = FakeConnector({"phone": "+70000000000"})
    with pytest.raises(Exception, match="no login in progress"):
        connector.resume_sync("0000")


def test_transfer_candidate_rejects_a_pair_across_an_exceeded_window() -> None:
    out_row = TransferMatchRow(id=1, date="2026-01-01", amount=-5000, account_id=10, currency="RUB")
    in_row = TransferMatchRow(id=2, date="2026-01-09", amount=5000, account_id=11, currency="RUB")
    assert _transfer_candidate(out_row, in_row, ("RUB", 5000), 1, frozenset()) is None


def test_import_row_serializes_itself_for_the_ingest_boundary() -> None:
    row = ImportRow(
        date="2026-01-01",
        amount=-5000,
        description="Lenta",
        bank_category="Supermarkets",
        mcc="5411",
        card="*1234",
        category_id=7,
    )
    assert row.to_ingest_dict() == {
        "date": "2026-01-01",
        "amount": -5000,
        "description": "Lenta",
        "bank_category": "Supermarkets",
        "mcc": "5411",
        "category_id": 7,
    }
