# Copyright (c) 2026
"""Bind isolated migration results to the current train. Manual records are for recovery only."""

import hashlib
import json
import os
import subprocess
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


def recovery_record(release):
    require(
        EVIDENCE.is_file() and not EVIDENCE.is_symlink(),
        "No compatibility evidence for pg-common",
    )
    record = json.loads(EVIDENCE.read_bytes())
    validate(record, release, datetime.now(UTC))
    return record


def fingerprint(root, base, candidate, digest, run):
    paths = [root / "charts/monori/files/schema_upgrade.py", root / "charts/monori/values.yaml"]
    paths += sorted((root / "charts/monori/templates").rglob("*"))
    result = hashlib.sha256(json.dumps([base, candidate, digest, run]).encode())
    for path in paths:
        if path.is_file():
            result.update(str(path.relative_to(root)).encode())
            result.update(hashlib.sha256(path.read_bytes()).digest())
    for name in ("values.yaml", "stages/prestable.yaml"):
        for line in (root / "deploy/monori" / name).read_text().splitlines():
            if not line.strip().startswith(("tag:", "digest:")):
                result.update((line + "\n").encode())
    return result.hexdigest()


def check_compatibility(release):
    if "SCHEMA_TEST" not in os.environ:
        return recovery_record(release)
    expected = fingerprint(
        Path("."),
        release["base"],
        release["revision"],
        release["archive_digest"],
        release["publisher"],
    )
    require(
        os.environ["SCHEMA_TEST"] == expected, "Migration test does not match this release or chart"
    )
    return {}


def verify_sync(root):
    import yaml

    for namespace, values in (
        ("monori", "values.yaml"),
        ("monori-prestable", "stages/prestable.yaml"),
    ):
        rendered = subprocess.check_output(
            [
                "helm",
                "template",
                namespace,
                "charts/monori",
                "-n",
                namespace,
                "-f",
                "deploy/monori/" + values,
            ],
            cwd=root,
            text=True,
            timeout=60,
        )
        workloads = {
            item["metadata"]["name"]: item["spec"]
            for item in yaml.safe_load_all(rendered)
            if item and item["kind"] == "Deployment"
        }
        for name in ("monori-sync", "monori-back"):
            spec = workloads[name]
            require(
                spec["replicas"] == 1 and spec["strategy"]["type"] == "Recreate",
                "Unsafe sync rollout",
            )
        if namespace == "monori-prestable":
            containers = workloads["monori-back"]["template"]["spec"]["containers"]
            [backend] = [c for c in containers if c["name"] == "back"]
            env = {e["name"]: e.get("value") for e in backend["env"]}
            require(
                env["MONORI_SYNC_BACKGROUND"] == env["MONORI_SYNC_SCHEDULES"] == "0"
                and env["MONORI_CONNECTIONS_READ_ONLY"] == "1",
                "Unsafe Prestable sync settings",
            )


if __name__ == "__main__":
    root = Path("homelab")
    verify_sync(root)
    checked = fingerprint(
        root,
        os.environ["BASE"],
        os.environ["GITHUB_SHA"],
        os.environ["DIGEST"],
        os.environ["GITHUB_RUN_ID"],
    )
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
        print(f"checked={checked}", file=outputs)
