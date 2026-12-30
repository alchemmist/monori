# Copyright (c) 2026
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import compatibility


class CompatibilityTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 28, 12, tzinfo=UTC)
        self.release = {
            "base": "a" * 40,
            "revision": "b" * 40,
            "archive_digest": "sha256:" + "c" * 64,
        }
        self.proof = dict(
            cluster="postgres/pg-common",
            predecessor=self.release["base"],
            candidate=self.release["revision"],
            archive_digest=self.release["archive_digest"],
            sync_owner="production",
            two_version_rw=True,
            sync_handoff=True,
            predecessor_healthy=True,
            compatibility_report="pair-test",
            operator="test",
            reviewed_utc="2026-12-28T11:00:00Z",
            expires_utc="2026-12-28T14:00:00Z",
        )

    def test_only_matching_verified_evidence(self):
        compatibility.validate(self.proof, self.release, self.now)
        for key, wrong in {
            "cluster": "postgres/pg-internal",
            "predecessor": "other",
            "candidate": "other",
            "archive_digest": "different",
            "sync_owner": "prestable",
            "two_version_rw": False,
            "sync_handoff": False,
            "predecessor_healthy": False,
            "operator": "  ",
            "compatibility_report": "",
            "expires_utc": "2026-12-28T12:00:00Z",
            "reviewed_utc": "2026-12-28T13:00:00Z",
        }.items():
            with self.subTest(key=key), self.assertRaises(SystemExit):
                compatibility.validate(self.proof | {key: wrong}, self.release, self.now)

    def test_missing_file_or_link_never_authorizes(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "compatibility.json"
            with patch.object(compatibility, "EVIDENCE", path):
                with self.assertRaises(SystemExit):
                    compatibility.check_compatibility(self.release)
                path.symlink_to(Path(__file__).resolve())
                with self.assertRaises(SystemExit):
                    compatibility.check_compatibility(self.release)
