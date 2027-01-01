# Copyright (c) 2026
import os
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


class AutomatedCheck(unittest.TestCase):
    def test_receipt_is_specific_to_run_archive_and_chart(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in ("deploy/monori/values.yaml", "deploy/monori/stages/prestable.yaml"):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("statefulRecreate: true\n")
            args = ("a", "b", "sha256:digest", "42")
            result = compatibility.fingerprint(root, *args)
            for index in range(len(args)):
                changed = list(args)
                changed[index] = "different"
                self.assertNotEqual(compatibility.fingerprint(root, *changed), result)
            file.write_text("statefulRecreate: false\n")
            self.assertNotEqual(compatibility.fingerprint(root, *args), result)

    def test_ordinary_release_never_needs_operator_evidence(self):
        release = dict(base="a", revision="b", archive_digest="digest", publisher="42")
        with (
            patch.dict(os.environ, SCHEMA_TEST="receipt"),
            patch.object(compatibility, "fingerprint", return_value="receipt"),
            patch.object(compatibility, "recovery_record") as recovery,
        ):
            self.assertEqual(compatibility.check_compatibility(release), {})
            recovery.assert_not_called()
            os.environ["SCHEMA_TEST"] = "stale"
            self.assertRaises(SystemExit, compatibility.check_compatibility, release)
