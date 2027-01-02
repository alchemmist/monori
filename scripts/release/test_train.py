# Copyright (c) 2026
import os
import unittest
from unittest.mock import patch

import train


class TrainTest(unittest.TestCase):
    def setUp(self):
        self.request = {"head_sha": "a" * 40, "trigger": "schedule"}
        self.base = "b" * 40
        self.run = {
            "path": train.TRAIN,
            "head_sha": self.request["head_sha"],
            "head_branch": "main",
            "head_repository": {"full_name": train.REPO},
            "event": "schedule",
            "id": 71,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
        }

    def test_only_reviewed_production_tree_can_supply_graph_base(self):
        old = "98a80e3f04d27d0f47c8087377ed97d34176bda0"
        new = "278beb5311bb3bef55cbd80d8b1a4d151e0cdea3"
        records = [
            {"sha": sha, "tree": {"sha": "ec443e6bd0b28ecb21a5b26362326d8628edfa4a"}}
            for sha in (old, new)
        ]
        with patch.object(train, "api", side_effect=records):
            self.assertEqual(train.graph_base(old), new)
        records[1]["tree"]["sha"] = "wrong"
        with patch.object(train, "api", side_effect=records), self.assertRaises(SystemExit):
            train.graph_base(old)

    def test_only_gitops_supplies_the_diff_base(self):
        with (
            patch.object(train, "production", return_value=self.base),
            patch.object(train, "api", side_effect=AssertionError("Unexpected history lookup")),
        ):
            result = train.resolve(self.request)
            self.assertEqual(result["base_sha"], self.base)
            self.assertEqual(result["reason"], "admitted")
            with self.assertRaisesRegex(SystemExit, "already deployed"):
                train.resolve(dict(self.request, head_sha=self.base))

    def test_publish_retry_only_before_deployment(self):
        jobs = [{"name": "publish", "conclusion": "failure"}]
        train.require_failed_publish(jobs)
        for name in train.DEPLOYMENT_JOBS | {"Web E2E · Chromium (1/2)"}:
            with self.subTest(name=name):
                train.require_failed_publish([*jobs, dict(name=name, conclusion="skipped")])
                with self.assertRaises(SystemExit):
                    train.require_failed_publish([*jobs, dict(name=name, conclusion="success")])
        for title in train.ADVISORY:
            train.require_failed_publish([*jobs, {"name": title, "conclusion": "failure"}])
        for name, result in (
            ("dev", "success"),
            ("dev / deploy", "success"),
            ("downstream / migrate", "success"),
            ("lint", "failure"),
            ("candidate", "skipped"),
        ):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                train.require_failed_publish([*jobs, {"name": name, "conclusion": result}])

    def test_pinned_publication_retry_requires_a_failed_marker(self):
        transfer = dict(name="Transient registry failure", conclusion="failure")
        publish = dict(name="publish", conclusion="failure", steps=[transfer])
        train.require_failed_publish([publish], clock=True)
        for steps in ([], [dict(transfer, conclusion="skipped")], [dict(transfer, name="login")]):
            with self.subTest(steps=steps), self.assertRaises(SystemExit):
                train.require_failed_publish([dict(publish, steps=steps)], clock=True)

    def test_pinned_publication_retry_rechecks_current_main(self):
        run = dict(self.run, event="workflow_dispatch", run_attempt=2)
        env = dict(
            GITHUB_RUN_ID="71",
            GITHUB_RUN_ATTEMPT="2",
            GITHUB_SHA=run["head_sha"],
            MAIN_SHA=run["head_sha"],
        )
        marker = dict(name="Transient registry failure", conclusion="failure")
        jobs = [
            dict(name="qg-verified", conclusion="success"),
            dict(name="publish", conclusion="failure", steps=[marker]),
        ]
        with (
            patch.dict(os.environ, env),
            patch.object(train, "attempt_jobs", return_value=jobs),
            patch.object(
                train, "api", return_value=dict(protected=True, commit=dict(sha="d" * 40))
            ),
            self.assertRaisesRegex(SystemExit, "Protected main moved"),
        ):
            train.claim({"workflow_run": run}, publishing=True)

    def test_green_skip_never_claims_an_artifact(self):
        evidence = {"total_count": 1, "jobs": [{"name": "qg-verified", "conclusion": "skipped"}]}
        with (
            patch.object(train, "api", return_value=evidence),
            patch.object(train, "production") as production,
        ):
            with self.assertRaises(SystemExit):
                train.claim({"workflow_run": self.run})
            production.assert_not_called()

    def test_receipt_is_bound_to_attempt_graph_base_and_bundle(self):
        artifact = {"id": 42, "name": "images-71-1", "digest": "sha256:" + "a" * 64}
        receipt = {
            "repository": train.REPO,
            "flow": "release",
            "trigger": "schedule",
            "run_id": "71",
            "attempt": "1",
            "head_sha": "a" * 40,
            "base_sha": self.base,
            "graph_digest": "graph",
            "base_ref": "refs/heads/main",
            "artifact": artifact,
        }
        bundle = {**artifact, "expired": False}
        train.verify(self.run, receipt, "graph", bundle, self.base)
        retry = dict(self.run, status="in_progress", conclusion=None, run_attempt=2)
        train.verify(retry, receipt, "graph", bundle, self.base, current=True, attempt=2)
        with self.assertRaises(SystemExit):
            train.verify(retry, receipt, "graph", bundle, self.base, current=True)
        for field in receipt:
            with self.subTest(field=field), self.assertRaises(SystemExit):
                train.verify(self.run, {**receipt, field: None}, "graph", bundle, self.base)
        with self.assertRaises(SystemExit):
            train.verify(self.run, receipt, "graph", {**bundle, "expired": True}, self.base)

    def test_mixed_gitops_revisions_are_rejected(self):
        text = "images:\n" + "".join(
            f"  {key}:\n    repository: harbor.socrat.alchemmist.xyz/monori/monori\n"
            f"    tag: {self.base}\n    digest: sha256:{'a' * 64}\n"
            for key in ("front", "back", "sync")
        )
        self.assertEqual(train.gitops(text)[0], self.base)
        with self.assertRaises(SystemExit):
            train.gitops(text.replace(self.base, "c" * 40, 1))
