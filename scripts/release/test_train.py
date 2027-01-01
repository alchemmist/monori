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

    def test_newest_lease_is_not_largest_artifact_id(self):
        def lease(artifact, run_id, timestamp):
            return {
                "id": artifact,
                "created_at": timestamp,
                "workflow_run": {
                    "id": run_id,
                    "head_branch": "main",
                    "repository_id": 1,
                    "head_repository_id": 1,
                },
            }

        old = lease(18317649010, 52936611516, "2026-12-31T09:06:34Z")
        new = lease(18317119173, 52936884114, "2026-12-31T09:08:32Z")
        page = {"artifacts": [old, new], "total_count": 2}
        newest = dict(self.run, id=52936884114)
        with patch.object(train, "api", side_effect=[page, newest, self.run]):
            self.assertEqual(next(train.leases()), newest)
        old["created_at"] = new["created_at"]
        with (
            patch.object(train, "api", side_effect=[page, self.run, newest]),
            self.assertRaises(SystemExit),
        ):
            next(train.leases())

    def test_missing_lease_history_fails_closed(self):
        page = {"artifacts": [], "total_count": 101}
        with patch.object(train, "api", return_value=page) as api, self.assertRaises(SystemExit):
            next(train.leases())
        self.assertTrue(api.call_args.args[0].endswith("&page=2"))

    def test_hotfix_starting_after_dispatch_defers_admission(self):
        request = dict(self.request, trigger="workflow_dispatch")
        with (
            patch.object(
                train,
                "api",
                side_effect=[{"workflow_runs": [{"status": "in_progress"}]}],
            ) as api,
            patch.object(train, "raw"),
            patch.object(train, "gitops", return_value=(self.base, {})),
            patch.object(train, "production") as production,
        ):
            self.assertEqual(train.resolve(request)["reason"], "busy")
            self.assertIn("/hotfix.yml/", api.call_args.args[0])
            production.assert_not_called()

    def test_continuous_pushes_do_not_displace_candidate(self):
        self.assertEqual(train.reason(self.request, self.base, []), "admitted")
        later = {**self.request, "head_sha": "e" * 40}
        running = {**self.run, "status": "in_progress"}
        self.assertEqual(train.reason(later, self.base, [running]), "busy")
        self.assertEqual(train.reason(later, self.base, [self.run]), "busy")
        self.assertEqual(train.reason(later, self.run["head_sha"], [self.run]), "admitted")
        self.assertEqual(train.reason(later, later["head_sha"], []), "unchanged")

    def test_dev_only_never_masks_a_production_lease(self):
        dev = dict(
            self.run, event="workflow_dispatch", display_title="Dev only " + self.run["head_sha"]
        )
        jobs = [
            dict(name="dev / accept", conclusion="success"),
            dict(name="downstream", conclusion="skipped"),
            dict(name="production-maintenance", conclusion="skipped"),
        ]
        with patch.object(train, "attempt_jobs", return_value=jobs):
            self.assertEqual(train.reason(self.request, self.base, [dev]), "admitted")
            self.assertEqual(train.reason(self.request, self.base, [dev, self.run]), "busy")
            jobs.append(dict(name="downstream / migrate", conclusion="success"))
            with self.assertRaises(SystemExit):
                train.reason(self.request, self.base, [dev])

    def test_quality_hold_manual_retry_and_infrastructure_budget(self):
        failed = {**self.run, "conclusion": "failure"}
        self.assertEqual(train.reason(self.request, self.base, [failed]), "quality-failed")
        manual = {**self.request, "trigger": "workflow_dispatch"}
        self.assertEqual(train.reason(manual, self.base, [failed]), "admitted")
        fixed = {**self.request, "head_sha": "f" * 40}
        self.assertEqual(train.reason(fixed, self.base, [failed]), "admitted")
        timeout = {**self.run, "conclusion": "timed_out"}
        for count in (1, 2):
            self.assertEqual(train.reason(self.request, self.base, [timeout] * count), "admitted")
        self.assertEqual(train.reason(self.request, self.base, [timeout] * 3), "retry-exhausted")

    def test_pinned_clock_cannot_retry_a_failed_sha_like_a_manual_dispatch(self):
        request = dict(self.request, trigger="workflow_dispatch")
        for conclusion in ("failure", "cancelled", "timed_out", "stale", "startup_failure"):
            history = [dict(self.run, conclusion=conclusion)]
            with self.subTest(conclusion=conclusion):
                self.assertEqual(
                    train.reason(request, self.base, history, clock=True), "quality-failed"
                )
                self.assertEqual(train.reason(request, self.base, history), "admitted")

    def test_recovery_requires_exact_original_main_success(self):
        run = dict(self.run, status="completed", repository={"full_name": train.REPO})
        with patch.object(train, "api", return_value=run) as api:
            with self.assertRaises(SystemExit):
                train.recovery_run("71/jobs")
            api.assert_not_called()
            self.assertEqual(train.recovery_run("71"), run)
            for change in (
                {"id": 72},
                {"event": "workflow_dispatch", "display_title": "Dev only " + run["head_sha"]},
                {"run_attempt": 2},
                {"conclusion": "failure"},
                {"head_branch": "topic"},
                {"event": "pull_request"},
                {"path": "other"},
                {"head_repository": {"full_name": "other/repo"}},
            ):
                api.return_value = {**run, **change}
                with self.subTest(change=change), self.assertRaises(SystemExit):
                    train.recovery_run("71")

    def test_publish_retry_only_before_deployment(self):
        jobs = [{"name": "publish", "conclusion": "failure"}]
        train.require_failed_publish(jobs)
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
            patch.object(train, "leases") as leases,
        ):
            with self.assertRaises(SystemExit):
                train.claim({"workflow_run": self.run})
            leases.assert_not_called()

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
