# Copyright (c) 2026
"""Serve the built web app with an isolated, offline bank for the browser journey."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import uvicorn

from monori.server.app.connectors import base
from monori.server.app.connectors.periods import PullPlan, SyncBatch, SyncCapabilities, SyncPeriod


class OfflineBank(base.Connector):
    bank = "offline"
    kind = "fixture"
    label = "Offline Bank"
    capabilities = SyncCapabilities(
        timezone=ZoneInfo("Europe/Moscow"), selection="range", history="unknown", resume="window"
    )

    def pull(self, plan: PullPlan, window: SyncPeriod) -> SyncBatch:
        assert plan.period == window
        raise base.SmsRequiredError(base.ConnectorChallenge(kind="code", prompt="Enter test code"))

    def resume_pull(self, plan: PullPlan, code: str) -> SyncBatch:
        assert code == "123456"
        row = base.SyncRow(plan.period.end.isoformat(), -100, "Offline purchase", "", "", "")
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
            MONORI_SYNC_BACKGROUND="1",
        )
        base.available_connectors()
        base.REGISTRY.clear()
        base.register(OfflineBank)
        uvicorn.run("monori.server.app.main:app", host="127.0.0.1", port=18079)


if __name__ == "__main__":
    serve()
