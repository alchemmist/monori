# Copyright (c) 2026
import os
import unittest
from unittest.mock import call, patch

import deployment
import train


class DeploymentTest(unittest.TestCase):
    def test_release_requires_staging_before_accessing_gitops(self):
        for env in ({}, {"MONORI_STAGED": "disabled"}):
            with (
                patch.dict(os.environ, env, clear=True),
                self.assertRaisesRegex(SystemExit, "Staged release required"),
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

    def test_failed_deployment_is_not_a_release_hold_but_cannot_authorize_notes(self):
        with (
            patch.object(train, "raw"),
            patch.object(train, "gitops", return_value=(self.sha, self.images)) as gitops,
            patch.object(train, "current_deployment", return_value=self.record),
            patch.object(train, "api") as api,
        ):
            api.return_value = [{**self.success, "state": "failure"}]
            self.assertEqual(train.production(), self.sha)
            api.assert_not_called()
            with self.assertRaisesRegex(SystemExit, "not confirmed"):
                train.confirmed_production()
            api.return_value = [self.success]
            self.assertEqual(train.confirmed_production(), self.record)
            gitops.return_value = ("c" * 40, self.images)
            with self.assertRaisesRegex(SystemExit, "drift"):
                train.confirmed_production()

    def test_missing_deployment_cannot_authorize_release_notes(self):
        with (
            patch.object(train, "raw", return_value=""),
            patch.object(train, "gitops", return_value=(self.sha, self.images)),
            patch.object(train, "api", return_value=[]),
            self.assertRaisesRegex(SystemExit, "Deployment drift"),
        ):
            train.confirmed_production()

    def test_success_for_another_image_set_cannot_authorize_release_notes(self):
        changed = dict(self.images, sync="sha256:" + "e" * 64)
        with (
            patch.object(train, "raw", return_value=""),
            patch.object(train, "gitops", return_value=(self.sha, changed)),
            patch.object(train, "api", side_effect=[[self.record], [self.success]]),
            self.assertRaisesRegex(SystemExit, "Deployment drift"),
        ):
            train.confirmed_production()

    def test_only_the_deploying_bot_can_confirm_a_rollout(self):
        status = dict(self.success, creator={"login": "another-bot"})
        with (
            patch.object(train, "raw", return_value=""),
            patch.object(train, "gitops", return_value=(self.sha, self.images)),
            patch.object(train, "api", side_effect=[[self.record], [status]]),
            self.assertRaisesRegex(SystemExit, "not confirmed"),
        ):
            train.confirmed_production()

    def test_rollback_rejects_stale_base_before_loading_target(self):
        with (
            patch.dict(os.environ, BASE_SHA="c" * 40),
            patch.object(deployment, "raw", return_value=""),
            patch.object(deployment, "gitops", return_value=(self.sha, self.images)),
            patch.object(deployment, "rollback") as target,
            patch.object(deployment, "post") as post,
        ):
            with self.assertRaisesRegex(SystemExit, "Expected current GitOps SHA changed"):
                deployment.run("rollback")
            target.assert_not_called()
            post.assert_not_called()

    def test_observer_failure_never_reports_success(self):
        with (
            patch.dict(
                os.environ,
                BASE_SHA="d" * 40,
                ARGOCD_MONORI_TOKEN="test",
                GITHUB_RUN_ID="1",
                TARGET_ID="30",
            ),
            patch.object(deployment, "raw"),
            patch.object(deployment, "gitops", return_value=("d" * 40, self.images)),
            patch.object(deployment, "healthy", return_value=True),
            patch.object(deployment, "rollback", return_value=(self.sha, self.images)),
            patch.object(deployment, "post", return_value=self.record),
            patch.object(deployment, "report") as report,
            patch.object(deployment, "promote") as promote,
            patch.object(deployment, "wait_for_rollout", side_effect=SystemExit),
            self.assertRaises(SystemExit),
        ):
            deployment.run("rollback")
        promote.assert_called_once()
        self.assertEqual(report.call_args_list, [call(31, "in_progress"), call(31, "failure")])
