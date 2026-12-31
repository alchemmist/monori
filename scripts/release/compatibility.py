# Copyright (c) 2026
"""Validate time-bounded operator evidence on the trusted GitOps branch."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from train import require

EVIDENCE = Path("deploy/monori/stages/compatibility.json")


def instant(value):
    stamp = datetime.fromisoformat(value)
    require(stamp.tzinfo is not None, "Missing compatibility timezone")
    return stamp.astimezone(UTC)


def validate(record, release, now):
    require(record["cluster"] == "postgres/pg-common", "Wrong compatibility cluster")
    require(
        record["predecessor"] == release["base"]
        and record["candidate"] == release["revision"]
        and record["archive_digest"] == release["archive_digest"],
        "Compatibility proof belongs to another release",
    )
    require(record["sync_owner"] == "production", "Ambiguous sync ownership")
    for key in ("two_version_rw", "sync_handoff", "predecessor_healthy"):
        require(record[key] is True, f"Unverified shared database condition: {key}")
    for key in ("compatibility_report", "operator"):
        require(isinstance(record[key], str) and record[key].strip(), f"Missing {key}")
    reviewed = instant(record["reviewed_utc"])
    expires = instant(record["expires_utc"])
    require(reviewed <= now < expires, "Expired or inconsistent compatibility proof")
    require(
        expires - reviewed <= timedelta(hours=4), "Compatibility approval window exceeds four hours"
    )


def check_compatibility(release):
    require(
        EVIDENCE.is_file() and not EVIDENCE.is_symlink(),
        "No compatibility evidence for pg-common",
    )
    record = json.loads(EVIDENCE.read_bytes())
    validate(record, release, datetime.now(UTC))
    return record
