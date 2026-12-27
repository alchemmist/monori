# Copyright (c) 2026
"""Reconcile legacy bank deliveries with existing occurrences."""

from collections import Counter
from dataclasses import dataclass

from monori.server.app import db as dbmod
from monori.server.app.card_routing import card_digits
from monori.server.app.connectors.base import SyncRow
from monori.server.app.importer import tx_hash
from monori.server.app.ingest import (
    DeliveryScope,
    drop_already_present,
    fill_missing_details,
    historical_day_counts,
    reserve_exact_rows,
)


def _legacy_delivery(
    c: dbmod.DatabaseConnection,
    uid: int,
    pending: list[tuple[int, SyncRow]],
    other_product: str | None,
    *,
    mirrored: bool,
) -> tuple[dict[int, list[SyncRow]], int]:
    """Keep the original routing decisions through both occurrence checks."""
    hashes = [tx_hash(target, item.date, item.amount, item.description) for target, item in pending]
    matched, reserved = reserve_exact_rows(c, uid, hashes, exclude_bank=other_product)
    remaining: dict[int, list[SyncRow]] = {}
    for i, (target, item) in enumerate(pending):
        if i not in matched:
            remaining.setdefault(target, []).append(item)
    redelivered = len(matched)
    routed: dict[int, list[SyncRow]] = {}
    for target, items in remaining.items():
        counts = historical_day_counts(
            c,
            uid,
            exclude_bank=other_product,
            scope=DeliveryScope(target, reserved, mirrored),
        )
        kept, dropped = drop_already_present(items, counts)
        if kept:
            routed[target] = kept
        redelivered += dropped
    return routed, redelivered


@dataclass(frozen=True, slots=True)
class DeliverySource:
    """Bank and account identity of the source statement."""

    uid: int
    cid: int
    bank: str
    account_id: int


def reconcile(
    c: dbmod.DatabaseConnection,
    source: DeliverySource,
    routed: dict[int, list[SyncRow]],
    unmapped: dict[str, int],
    *,
    scoped: bool,
) -> tuple[dict[int, list[SyncRow]], dict[str, int], int]:
    """Keep only undelivered bank rows and their unresolved card counts."""
    uid, cid, account_id, bank = source.uid, source.cid, source.account_id, source.bank
    pending = [(target, item) for target, items in routed.items() for item in items]
    if any(item.bank_operation for _, item in pending):
        fill_missing_details(c, pending, set(), source=(uid, cid, account_id))
    other_product = {"split": "yandex_pay", "yandex_pay": "split"}.get(bank)
    routed, redelivered = _legacy_delivery(
        c, uid, pending, other_product, mirrored=len(routed) == 1 and not scoped
    )
    tails = Counter(card_digits(item.card)[-4:] for items in routed.values() for item in items)
    tails.pop("", None)
    unmapped = {tail: n for tail, n in tails.items() if tail in unmapped}
    return routed, unmapped, redelivered
