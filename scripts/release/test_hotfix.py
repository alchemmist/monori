# Copyright (c) 2026
import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import deployment
import hotfix


class HotfixTest(unittest.TestCase):
    def test_manual_revision_selection(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            git = hotfix.git
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.org")
            git("config", "commit.gpgsign", "false")
            git("commit", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            git("commit", "--allow-empty", "-m", "next")
            sha = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", sha)
            git("update-ref", "refs/remotes/origin/feature/fix", sha)
            git("tag", "-a", "v1", base, "-m", "old release")
            for source in ("main", "feature/fix", sha, sha[:9]):
                self.assertEqual(hotfix.resolve(source), sha)
            self.assertEqual(hotfix.resolve("v1"), base)
            git("tag", "main", base)
            with self.assertRaises(SystemExit):
                hotfix.resolve("main")
            self.assertEqual(hotfix.resolve("refs/heads/main"), sha)
            self.assertEqual(hotfix.resolve("refs/tags/main"), base)
        for ref in ("", "--help", "branch/x~", "HEAD", "main^", "main:Makefile"):
            with self.assertRaises(SystemExit):
                hotfix.resolve(ref)

    def test_stale_approval_and_rollback(self):
        self.check_rollback("b" * 40, "release")

    def test_rebuild_same_revision_after_rollback(self):
        self.check_rollback("a" * 40, "rollback")

    def test_failed_hotfix_cannot_repin_older_schema(self):
        for revision in ("0048", "invalid"):
            with self.subTest(revision=revision):
                self.check_rollback("b" * 40, "release", revision)

    def check_rollback(self, sha, mode, revision="0047"):
        base = "a" * 40
        images = {k: "sha256:" + "d" * 64 for k in ("front", "back", "sync")}
        old = {**images, "front": "sha256:" + "a" * 64}
        prior = {"id": 1, "sha": base, "payload": {"mode": mode, "images": old}}
        new = {"id": 2, "sha": sha, "payload": {"mode": "hotfix", "images": images}}

        def read_source(repo, path, ref):
            if path == "server/postgres/revision":
                self.assertEqual(repo, deployment.REPO)
                return {base: "0047", sha: revision}[ref]
            return ""

        with (
            patch.dict(
                os.environ,
                BASE_SHA=base,
                SOURCE_SHA=sha,
                PREVIOUS="0",
                ARGOCD_MONORI_TOKEN="test",
                GITHUB_RUN_ID="1",
                GITHUB_EVENT_NAME="workflow_dispatch",
            ),
            patch("sys.argv", ["deployment.py", "hotfix", "images.json"]),
            patch.object(Path, "read_text", return_value=json.dumps(images)),
            patch.object(deployment, "raw", side_effect=read_source),
            patch.object(deployment, "gitops", side_effect=[(base, old)] * 2 + [(sha, images)] * 2),
            patch.object(deployment, "current_deployment", side_effect=[prior, prior, new, new]),
            patch.object(deployment, "healthy", return_value=False),
            patch.object(deployment, "production", return_value=base),
            patch.object(deployment, "post", side_effect=[new, {"id": 3, "sha": base}]),
            patch.object(deployment, "report") as report,
            patch.object(deployment, "promote") as promote,
            patch.object(deployment, "rollback", return_value=(base, old)) as rollback,
            patch.object(deployment, "wait_for_rollout", side_effect=[SystemExit("timeout"), None]),
        ):
            with self.assertRaisesRegex(SystemExit, "Stale approval"):
                deployment.run("hotfix")
            promote.assert_not_called()
            os.environ["PREVIOUS"] = "1"
            if revision != "0047":
                with self.assertRaisesRegex(SystemExit, "Automatic rollback blocked"):
                    deployment.run("hotfix")
                rollback.assert_not_called()
                promote.assert_called_once_with(base, sha, images)
                report.assert_called_with(2, "failure")
                return
            with self.assertRaisesRegex(SystemExit, "timeout"):
                deployment.run("hotfix")
            rollback.assert_called_once_with("1")
            self.assertEqual(
                promote.call_args_list, [call(base, sha, images), call(sha, base, old)]
            )
            report.assert_called_with(3, "success")
