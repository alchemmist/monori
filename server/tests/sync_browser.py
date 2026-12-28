# Copyright (c) 2026
"""Serve the built web app with an isolated, offline bank for the browser journey."""

import os
import sys
from datetime import date
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import uvicorn

from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod


class OfflineBank(base.Connector):
    scheduled_session = True
    bank = "offline"
    kind = "fixture"
    label = "Offline Bank"
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"),
        selection="range",
        history="verified_end",
        resume="window",
        archive_boundary=True,
    )

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert plan.period == window
        raise base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter test code"))

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        assert code == "123456"
        self.session = {"offline": True}
        row = base.SyncRow(plan.period.end.isoformat(), -100, "Offline purchase", "", "", "")
        if plan.period.start is None:
            old = base.SyncRow("2019-01-31", -200, "Archived purchase", "", "", "")
            return SyncBatch(
                window=plan.period,
                rows=(old, row),
                evidence="history_end",
                archive_start=date(2018, 1, 1),
            )
        return SyncBatch(window=plan.period, rows=(row,), evidence="export")


def serve() -> None:
    """Set database paths before importing the application; never dispatch to a bank."""
    with TemporaryDirectory() as root:
        for name in tuple(os.environ):
            if name.startswith("MONORI_"):
                del os.environ[name]
        os.environ.update(
            MONORI_DB=str(Path(root) / "browser.db"),
            MONORI_STATIC_DIR="web/dist",
            MONORI_MANUAL_PERIODS="1",
            MONORI_SYNC_SCHEDULES="1",
            MONORI_VERIFIED_REFRESH="1",
            MONORI_SYNC_ARCHIVE="1",
            MONORI_SYNC_BACKGROUND="1",
        )
        offline = import_module("monori.server.fixtures.offline")

        pool = Path(root) / "pool"
        records = offline.prepare_offline(Path(root) / "browser.db", visual=False)
        (pool / "sync").mkdir(mode=0o700, parents=True)
        for index, record in enumerate(records):
            with (pool / "sync" / f"{index:04d}.json").open("x") as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(record)

        sys.stderr.write(f"Set E2E_HOUSEHOLDS={pool} for the local sync test.\n")
        base.available_connectors()
        base.REGISTRY.clear()
        base.register(OfflineBank)
        uvicorn.run("monori.server.app.main:app", host="127.0.0.1", port=18079)


if __name__ == "__main__":
    serve()
