# Copyright (c) 2026
"""Rehearse exact identity reservations in memory on a frozen copy, never on a live writer."""

import hashlib
import re
import sqlite3
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

import psycopg

from monori.server.app.currencies import CURRENCIES, normalize
from monori.server.app.importer import ImportRow, tx_hash
from scripts.legacy_currency_inventory import currency_resolution

BATCH = """
    SELECT t.id, t.account_id, t.date, t.amount, t.description, t.hash, t.currency,
           a.currency, t.source, t.import_account_id, t.import_hash, original.id
    FROM transactions AS t JOIN accounts AS a ON a.id = t.account_id
    LEFT JOIN accounts AS original
        ON original.id = t.import_account_id AND original.user_id = a.user_id
    WHERE a.user_id = ? AND t.id >= ? ORDER BY t.id LIMIT ?
"""


class _Entry(NamedTuple):
    id: int
    account_id: int
    date: str
    amount: int
    description: str
    digest: str
    currency: str | None
    account_currency: str | None
    source: str
    import_account_id: int | None
    import_hash: str | None
    owned_original: int | None


@dataclass(frozen=True, repr=False)
class StagedIdentity:
    """Separate the retained keys from the verified current candidate."""

    id: int
    legacy_current: str
    legacy_original: str | None
    current: str | None = None
    original_currency_unconfirmed: bool = False
    blocker: str | None = None


def _bind(digest: str, code: str) -> str:
    return hashlib.sha256(f"{digest}|{code}".encode()).hexdigest()


def _original_blocker(row: _Entry) -> str | None:
    if row.import_hash is None:
        if row.source == "import" or row.import_account_id is not None:
            return "invalid_original"
        return None
    if row.owned_original is None:
        return "unscoped_original"
    if not re.fullmatch("[0-9a-f]{64}", row.import_hash) or (
        row.import_hash == row.digest and row.account_id != row.import_account_id
    ):
        return "invalid_original"
    return None


def _stage(row: _Entry) -> StagedIdentity:
    reason: str | None
    label, code = currency_resolution(row.currency, row.account_currency)
    if label.startswith("inferred/"):
        reason = "inferred_unconfirmed"
    elif code not in CURRENCIES:
        reason = "unresolved_currency"
    elif row.digest != tx_hash(row.account_id, row.date, row.amount, row.description):
        reason = "stale_current"
    else:
        reason = _original_blocker(row)
    if reason:
        return StagedIdentity(row.id, row.digest, row.import_hash, blocker=reason)
    return StagedIdentity(
        row.id,
        row.digest,
        row.import_hash,
        current=_bind(row.digest, code),
        original_currency_unconfirmed=row.import_hash is not None and row.import_hash != row.digest,
    )


type _Positions = defaultdict[str, deque[int]]


def _reserve(
    positions: _Positions,
    matches: dict[int, int],
    tx_id: int,
    current: str | None,
    original: str | None = None,
) -> None:
    for key in (current, original):
        if key is not None and (pending := positions.get(key)):
            matches[pending.popleft()] = tx_id
            break


class ExactReplay:
    """Compare reserve_exact_rows with currency-bound keys for one reviewed delivery."""

    def __init__(self, user_id: int, rows: Iterable[ImportRow]) -> None:
        """Index reviewed positions in input order without trusting a client-supplied digest."""
        self._user_id = user_id
        self._legacy: _Positions = defaultdict(deque)
        self._candidate: _Positions = defaultdict(deque)
        self.legacy_matches: dict[int, int] = {}
        self.candidate_matches: dict[int, int] = {}
        self.blockers: Counter[str] = Counter()
        self.unconfirmed_originals = 0
        self.after_id: int | None = None
        for index, row in enumerate(rows):
            code = normalize(row.currency, "")
            if row.account_id is None or code not in CURRENCIES:
                msg = "Each reviewed row needs an account and known currency"
                raise ValueError(msg)
            digest = tx_hash(row.account_id, row.date, row.amount, row.description)
            self._legacy[digest].append(index)
            self._candidate[_bind(digest, code)].append(index)

    def advance(
        self, connection: sqlite3.Connection | psycopg.Connection, *, batch_size: int
    ) -> list[StagedIdentity]:
        """Stage a whole page before consuming occurrences. Resume only on the same frozen copy."""
        if type(batch_size) is not int or batch_size <= 0:
            msg = "Expected a positive batch size"
            raise ValueError(msg)
        if self.after_id == 2**63 - 1:
            return []
        start = -(2**63) if self.after_id is None else self.after_id + 1
        params = (self._user_id, start, batch_size)
        query = BATCH if isinstance(connection, sqlite3.Connection) else BATCH.replace("?", "%s")
        batch = [_stage(_Entry(*row)) for row in connection.execute(query, params)]
        for item in batch:
            _reserve(
                self._legacy,
                self.legacy_matches,
                item.id,
                item.legacy_current,
                item.legacy_original,
            )
            if item.blocker:
                self.blockers[item.blocker] += 1
            else:
                if item.original_currency_unconfirmed:
                    self.unconfirmed_originals += 1
                _reserve(self._candidate, self.candidate_matches, item.id, item.current)
            self.after_id = item.id
        return batch
