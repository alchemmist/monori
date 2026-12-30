# Copyright (c) 2026
import os
import unittest
from unittest.mock import call, patch

import deployment
import train


class DeploymentTest(unittest.TestCase):
    def test_release_requires_staging_before_accessing_gitops(self):
        for env in ({}, {"MONORI_STAGED": "disabled"}):
            with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(
                SystemExit, "Staged release required"
            ):
                deployment.run("release")

    def setUp(self):
        self.sha = "b" * 40
        self.images = {
            key: "sha256:" + h * 64 for key, h in zip(("front", "back", "sync"), "abc", strict=True)
        }
        self.status = {
            "sync": {"status": "Synced"},
            "health": {"status": "Healthy"},
            "summary": {"images": [deployment.REGISTRY + d for d in self.images.values()]},
            "resources": [
                {"kind": "Deployment", "name": name, "namespace": "monori", "status": "Synced"}
                for name in ("monori", "monori-back", "monori-sync")
            ],
        }
        self.app = {
            "metadata": {"name": "monori"},
            "spec": {"project": "default"},
            "status": self.status,
        }
        self.record = {
            "task": "monori-rollout",
            "environment": "production",
            "creator": {"login": "github-actions[bot]"},
            "sha": self.sha,
            "id": 31,
            "payload": {"images": self.images, "mode": "release"},
        }
        self.success = {"state": "success", "creator": {"login": "github-actions[bot]"}}

    def test_reconcile_only_acknowledges_the_reviewed_train(self):
        request = {"trigger": "schedule", "head_sha": "c" * 40}
        run = {"id": 71, "head_sha": "a" * 40, "status": "completed", "conclusion": "success"}
        self.assertEqual(train.reason(request, self.sha, [run], 71), "admitted")
        self.assertEqual(train.reason(request, self.sha, [run], 70), "busy")

    def test_rollout_checks_again_after_slow_cache_and_at_deadline(self):
        with (
            patch.object(deployment.time, "monotonic", side_effect=[0, 899, 901, 2160]),
            patch.object(deployment.time, "sleep") as sleep,
            patch.object(deployment, "healthy", side_effect=[False, True]),
            patch.object(deployment, "raw"),
            patch.object(deployment, "gitops", return_value=(self.sha, self.images)),
        ):
            deployment.wait_for_rollout(self.sha, self.images)
            sleep.assert_called_once_with(10)

    def test_rollout_still_fails_if_final_probe_is_unhealthy(self):
        with (
            patch.object(deployment.time, "monotonic", side_effect=[0, 2160]),
            patch.object(deployment, "healthy", return_value=False),
            self.assertRaisesRegex(SystemExit, "No matching healthy rollout"),
        ):
            deployment.wait_for_rollout(self.sha, self.images)

    def test_retained_hooks_do_not_mask_stale_or_unhealthy_replicas(self):
        pod = {
            "kind": "Pod",
            "namespace": "monori",
            "health": {"status": "Healthy"},
            "parentRefs": [{"kind": "ReplicaSet"}],
            "images": ["current"],
        }
        stale = dict(pod, images=["old"])
        hook = dict(stale, parentRefs=[{"kind": "Job", "name": "monori-schema"}])
        summary = {"current", "old"}
        tree = {"nodes": [pod, hook]}
        self.assertEqual(deployment.serving_images(tree, summary), {"current"})
        self.assertFalse(deployment.serving_images(tree, summary | {"unexplained"}))
        self.assertEqual(deployment.serving_images({"nodes": [pod, stale]}, summary), summary)
        pod["health"]["status"] = "Progressing"
        self.assertFalse(deployment.serving_images(tree, summary))

    def test_require_exact_images_and_health(self):
        self.assertTrue(deployment.synced(self.app, self.images))
        for key in ("sync", "health", "resources", "summary"):
            with self.subTest(key=key):
                status = {name: value for name, value in self.status.items() if name != key}
                self.assertFalse(deployment.synced({**self.app, "status": status}, self.images))
        self.assertFalse(deployment.synced(self.app, {**self.images, "sync": "sha256:" + "f" * 64}))

    def test_rollback_requires_trusted_success(self):
        with patch.object(deployment, "api", side_effect=[self.record, [self.success]]):
            self.assertEqual(deployment.rollback("31"), (self.sha, self.images))
        with (
            patch.object(
                deployment, "api", side_effect=[self.record, [{**self.success, "state": "failure"}]]
            ),
            self.assertRaises(SystemExit),
        ):
            deployment.rollback("31")
        with self.assertRaises(SystemExit):
            deployment.rollback("../deployments")

    def test_admission_blocks_drift_failure_and_rollback(self):
        with (
            patch.object(train, "raw"),
            patch.object(train, "gitops", return_value=(self.sha, self.images)) as gitops,
            patch.object(train, "current_deployment", return_value=self.record),
            patch.object(train, "api") as api,
        ):
            api.return_value = [self.success]
            self.assertEqual(train.production(), self.sha)
            api.return_value = [{**self.success, "state": "failure"}]
            with self.assertRaises(SystemExit):
                train.production()
            api.return_value = [self.success]
            self.record["payload"]["mode"] = "rollback"
            with self.assertRaises(SystemExit):
                train.production()
            self.record["payload"]["mode"] = "release"
            gitops.return_value = ("c" * 40, self.images)
            with self.assertRaises(SystemExit):
                train.production()

    def test_observer_failure_never_reports_success(self):
        with (
            patch.dict(
                os.environ, BASE_SHA=self.sha, ARGOCD_MONORI_TOKEN="test", GITHUB_RUN_ID="1"
            ),
            patch.object(deployment, "raw"),
            patch.object(deployment, "gitops", return_value=(self.sha, self.images)),
            patch.object(deployment, "current_deployment", return_value=None),
            patch.object(deployment, "healthy", return_value=True),
            patch.object(deployment, "leases", return_value=iter([])),
            patch.object(deployment, "post", return_value=self.record),
            patch.object(deployment, "report") as report,
            patch.object(deployment, "promote") as promote,
            patch.object(deployment, "wait_for_rollout", side_effect=SystemExit),
            self.assertRaises(SystemExit),
        ):
            deployment.run("reconcile")
        promote.assert_not_called()
        self.assertEqual(report.call_args_list, [call(31, "in_progress"), call(31, "failure")])
