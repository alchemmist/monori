# Copyright (c) 2026
"""Validate time-bounded operator evidence on the trusted GitOps branch."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from train import require

EVIDENCE = Path("deploy/monori/stages/recovery.json")


def instant(value):
    stamp = datetime.fromisoformat(value)
    require(stamp.tzinfo is not None, "Missing recovery timezone")
    return stamp.astimezone(UTC)


def validate(record, release, now):
    require(record["cluster"] == "postgres/pg-common", "Wrong recovery cluster")
    require(
        record["predecessor"] == release["base"]
        and record["candidate"] == release["revision"]
        and record["archive_digest"] == release["archive_digest"],
        "Recovery proof belongs to another release",
    )
    require(record["sync_owner"] == "production", "Ambiguous sync ownership")
    for key in ("independent_restore", "two_version_rw", "sync_handoff", "predecessor_healthy"):
        require(record[key] is True, f"Unverified shared database condition: {key}")
    for key in ("checkpoint_id", "restore_report", "compatibility_report", "operator"):
        require(isinstance(record[key], str) and record[key].strip(), f"Missing {key}")
    checkpoint = instant(record["checkpoint_utc"])
    restored = instant(record["restore_verified_utc"])
    expires = instant(record["expires_utc"])
    require(checkpoint <= restored <= now < expires, "Expired or inconsistent recovery proof")
    require(
        expires - checkpoint <= timedelta(hours=4), "Recovery approval window exceeds four hours"
    )


def check_recovery(release):
    require(
        EVIDENCE.is_file() and not EVIDENCE.is_symlink(),
        "No independent recovery evidence for pg-common",
    )
    validate(json.loads(EVIDENCE.read_bytes()), release, datetime.now(UTC))
