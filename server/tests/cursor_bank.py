# Copyright (c) 2026
"""Offline provider example. Only tests register this adapter."""

from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod


@dataclass(frozen=True)
class Page:
    """The provider binds each page to an account, a window and an immutable export."""

    account: str
    window: SyncPeriod
    export: str
    events: tuple[tuple[str, base.SyncRow], ...]
    following: str | None = field(repr=False)
    complete: bool = False


class CursorBank(base.Connector):
    """Fetch one finite statement; a failed pull restarts at its first page."""

    scheduled_session = True
    bank = "offline_cursor"
    kind = "fixture"
    label = "Offline Cursor Bank"
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("UTC"), selection="cursor", history="unknown", resume="replay"
    )

    def page(self, account: str, window: SyncPeriod, cursor: str | None) -> Page:
        """Simulate a rotating session and two overlapping pages, without network I/O."""
        session = self.session or {"rotation": 0}
        rotation = session.get("rotation")
        if type(rotation) is not int or rotation < 0:
            msg = "Open Monori to confirm access."
            raise base.PublicConnectorError(msg)
        self.session = {"rotation": rotation + 1}
        row = base.SyncRow(window.end.isoformat(), -200, "Offline purchase", "", "", "")
        if cursor is None:
            return Page(account, window, "statement", (("a", row),), "second")
        if cursor == "second":
            return Page(account, window, "statement", (("a", row), ("b", row)), None, complete=True)
        msg = "Expired continuation"
        raise base.ConnectorError(msg)

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        """Only a terminal statement can certify the window, including an empty one."""
        if not self.account_ref or window != plan.period or window.start is None:
            msg = "Invalid statement scope"
            raise base.ConnectorError(msg)
        records: dict[str, base.SyncRow] = {}
        seen: set[str] = set()
        cursor = None
        export = None
        for _ in range(32):
            page = self.page(self.account_ref, window, cursor)
            if (
                page.account != self.account_ref
                or page.window != window
                or not page.export
                or (export is not None and page.export != export)
                or len(page.events) > 250
            ):
                msg = "Invalid statement page"
                raise base.ConnectorError(msg)
            export = page.export
            for key, row in page.events:
                if not key or records.setdefault(key, row) != row:
                    msg = "Inconsistent statement identity"
                    raise base.ConnectorError(msg)
            cursor = page.following
            if cursor is None and page.complete:
                return SyncBatch(
                    window=window,
                    rows=tuple(records.values()),
                    evidence="export" if records else "empty",
                )
            if not cursor or cursor in seen or page.complete:
                msg = "Unverified statement continuation"
                raise base.ConnectorError(msg)
            seen.add(cursor)
        msg = "Statement page limit reached"
        raise base.ConnectorError(msg)
