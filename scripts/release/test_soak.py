# Copyright (c) 2026
import os
import unittest
import urllib.error
from unittest.mock import patch

import soak


class SoakTest(unittest.TestCase):
    def setUp(self):
        self.release = {"base": "a" * 40, "revision": "b" * 40, "publisher": "17", "attempt": "1"}
        self.release["images"] = {"back": "candidate"}
        self.run_info = {
            "display_title": "Release " + "b" * 40,
            "status": "in_progress",
            "conclusion": None,
            "run_attempt": 1,
            "event": "workflow_dispatch",
            "head_sha": "b" * 40,
            "id": 17,
            "path": ".github/workflows/github-release.yml",
            "head_branch": "main",
        }
        self.lease = self.enterContext(
            patch.object(soak, "leases", side_effect=lambda: iter([self.run_info]))
        )
        self.rules = {
            "can_admins_bypass": True,
            "protection_rules": [{"type": "wait_timer", "wait_timer": 60}],
        }
        self.policy = {"total_count": 1, "branch_policies": [{"name": "main", "type": "branch"}]}
        self.record = {
            "id": 71,
            "sha": "b" * 40,
            "payload": {"manifest": "19", "runId": 17},
            "creator": {"login": "github-actions[bot]"},
        }
        self.status = {"state": "success", "creator": {"login": "github-actions[bot]"}}
        self.enterContext(
            patch.dict(
                os.environ,
                GITHUB_RUN_ATTEMPT="1",
                APPROVED_PAIR="a" * 40 + ":" + "b" * 40,
                MANIFEST_ID="19",
                PRODUCTION_ID="72",
            )
        )
        self.enterContext(patch.object(soak, "api", side_effect=self.respond))
        self.enterContext(
            patch.object(
                soak,
                "current_deployment",
                return_value={"id": 72, "sha": "b" * 40, "payload": {"run": "17"}},
            )
        )
        self.compatibility = self.enterContext(patch.object(soak, "check_compatibility"))
        self.live = self.enterContext(patch.object(soak, "production", return_value="a" * 40))
        self.local = self.enterContext(patch.object(soak.Path, "read_text", return_value="live"))
        self.remote = self.enterContext(patch.object(soak, "raw", return_value="live"))
        pins = {
            "live": (self.release["base"], {"back": "serving"}),
            "prepared": (self.release["revision"], self.release["images"]),
            "tampered": (self.release["revision"], {"back": "other"}),
        }
        self.enterContext(patch.object(soak, "gitops", side_effect=pins.__getitem__))
        self.health = self.enterContext(patch.object(soak, "healthy", return_value=True))

    def respond(self, path):
        if path.endswith("/runs/17"):
            return self.run_info
        if path.endswith("/production-soak"):
            return self.rules
        if path.endswith("/deployment-branch-policies"):
            return self.policy
        if path.endswith("/71/statuses?per_page=1"):
            return [self.status]
        if "environment=prestable" in path:
            return [self.record]
        raise AssertionError(path)

    def test_only_fresh_publication_can_start_a_new_soak(self):
        self.run_info["run_attempt"] = 2
        with patch.dict(os.environ, GITHUB_RUN_ATTEMPT="2"):
            with self.assertRaises(SystemExit):
                soak.check_run(self.release)
            soak.check_run(dict(self.release, attempt="2"))

    def test_dev_only_and_lost_lease_cannot_authorize_writes(self):
        with (
            patch.dict(self.run_info, display_title="Dev only " + "b" * 40),
            self.assertRaisesRegex(SystemExit, "full release"),
        ):
            soak.check_run(self.release)
        for lease in ([], [dict(self.run_info, id=22)], [dict(self.run_info, run_attempt=2)]):
            self.lease.side_effect = lambda entries=lease: iter(entries)
            with self.assertRaisesRegex(SystemExit, "Lost release lease"):
                soak.check_run(self.release)
        self.compatibility.assert_not_called()

    def test_pre_push_checks_local_candidate_and_serving_predecessor_separately(self):
        self.local.return_value = "prepared"
        soak.check_run(self.release, committing=True)
        self.remote.assert_called_once_with("alchemmist/homelab", soak.VALUES, "main")
        self.health.assert_called_once_with({"back": "serving"})
        self.local.return_value = "tampered"
        with self.assertRaisesRegex(SystemExit, "Prepared GitOps pins"):
            soak.check_run(self.release, committing=True)
        self.local.return_value = "prepared"
        self.remote.return_value = "prepared"
        with self.assertRaisesRegex(SystemExit, "reviewed revision"):
            soak.check_run(self.release, committing=True)

    @patch.dict(os.environ, SLOT_ID="71", SLOT_GENERATION="verified")
    @patch.object(soak.time, "sleep")
    @patch.object(soak, "observe")
    def test_timeout_restarts_observation_and_revalidates_lease(self, observe, sleep):
        observe.side_effect = [TimeoutError(), {"generation": "verified"}]
        soak.confirm(self.release, committing=False)
        self.assertEqual(self.lease.call_count, 2)
        sleep.assert_called_once_with(3)
        observe.side_effect = [TimeoutError(), {"generation": "changed"}]
        with self.assertRaisesRegex(SystemExit, "changed during soak"):
            soak.confirm(self.release, committing=False)

    @patch.dict(os.environ, SLOT_ID="71", SLOT_GENERATION="verified")
    @patch.object(soak.time, "sleep")
    @patch.object(soak, "observe")
    def test_retry_budget_and_forbidden(self, observe, sleep):
        self.local.return_value = "prepared"
        observe.side_effect = urllib.error.URLError(TimeoutError())
        with self.assertRaises(urllib.error.URLError):
            soak.confirm(self.release, committing=True)
        self.assertEqual(observe.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        observe.side_effect = urllib.error.HTTPError("", 403, "Forbidden", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            soak.confirm(self.release, committing=True)
        self.assertEqual(observe.call_count, 4)
        self.assertEqual(sleep.call_count, 2)

    def test_expiry_and_cancel(self):
        soak.check_run(self.release)
        self.local.return_value = "prepared"
        soak.check_run(self.release, committing=True)
        for field, value in (
            ("status", "completed"),
            ("conclusion", "cancelled"),
            ("run_attempt", 2),
            ("head_branch", "other"),
        ):
            with (
                self.subTest(field=field),
                patch.dict(self.run_info, {field: value}),
                self.assertRaises(SystemExit),
            ):
                soak.check_run(self.release, committing=True)

    def test_compatibility_required_at_both_boundaries(self):
        self.compatibility.side_effect = SystemExit("No compatibility evidence")
        for committing in (False, True):
            with self.assertRaises(SystemExit):
                soak.check_run(self.release, committing=committing)
        self.live.assert_not_called()

    def test_drift(self):
        for settings, changes in (
            (self.rules, {"protection_rules": []}),
            (self.policy, {"total_count": 2}),
            (os.environ, {"APPROVED_PAIR": "stale"}),
        ):
            with patch.dict(settings, changes), self.assertRaises(SystemExit):
                soak.check_run(self.release)
        self.live.return_value = "c" * 40
        with self.assertRaises(SystemExit):
            soak.check_run(self.release)
        self.local.return_value = "prepared"
        self.health.return_value = False
        with self.assertRaises(SystemExit):
            soak.check_run(self.release, committing=True)

    def test_slot_must_still_belong_to_current_run_and_not_be_vetoed(self):
        soak.check_slot(self.release, "71")
        for target, changes in (
            (self.record, {"id": 72}),
            (self.record["payload"], {"manifest": "20"}),
            (self.status, {"state": "inactive"}),
        ):
            with patch.dict(target, changes), self.assertRaises(SystemExit):
                soak.check_slot(self.release, "71")
