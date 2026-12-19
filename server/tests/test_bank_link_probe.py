# Copyright (c) 2026
"""
Offline navigation evidence for bank transaction links.
"""

import pytest
from scripts.probe_bank_links import START, assess


@pytest.mark.parametrize("bank", START)
@pytest.mark.parametrize(
    ("separator", "part"), [("/", "path"), ("?id=", "query"), ("#", "fragment")]
)
def test_navigation(bank: str, separator: str, part: str) -> None:
    listing = START[bank]
    a, b = (listing + separator + key for key in ("private-a", "private-b"))
    assert (
        assess(bank, listing, [a, b], (a, b, a))
        == f"Candidate only; differs by {part}; unique list anchors: True"
    )
    assert assess(bank, listing, [a, a, b], (a, b, a)).endswith("anchors: False")
    assert assess(bank, listing, [], (a, a, a)) == "No distinct detail URLs"
    assert assess(bank, listing, [], (a, b, b)) == "Unstable detail URL"
    assert assess(bank, listing, [], (a, "https://other.invalid/", a)) == "Unexpected origin"
