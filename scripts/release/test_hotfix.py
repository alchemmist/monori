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
    def test_only_direct_app_delta(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            git = hotfix.git
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.org")
            git("config", "commit.gpgsign", "false")
            git("commit", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            for path in ("server/app/a.py", "server/migrations/a.py"):
                file = Path(path)
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("value = 1\n")
                git("add", path)
                git("commit", "-m", path)
                sha = git("rev-parse", "HEAD")
                if "migrations" in path:
                    with self.assertRaises(SystemExit):
                        hotfix.validate(base, sha)
                else:
                    hotfix.validate(base, sha)
                    with self.assertRaises(SystemExit):
                        hotfix.validate(sha, base)
        for ref in ("main", "--help", "hotfix/x~", "HEAD"):
            with self.assertRaises(SystemExit):
                hotfix.resolve(ref)

    def test_stale_approval_and_rollback(self):
        base, sha = "a" * 40, "b" * 40
        images = {k: "sha256:" + "d" * 64 for k in ("front", "back", "sync")}
        old = {**images, "front": "sha256:" + "a" * 64}
        prior = {"id": 1, "sha": base, "payload": {"mode": "release", "images": old}}
        new = {"id": 2, "sha": sha, "payload": {"mode": "hotfix", "images": images}}
        with (
            patch.dict(
                os.environ,
                BASE_SHA=base,
                SOURCE_SHA=sha,
                PREVIOUS="0",
                ARGOCD_MONORI_TOKEN="test",
                GITHUB_RUN_ID="1",
            ),
            patch("sys.argv", ["deployment.py", "hotfix", "images.json"]),
            patch.object(Path, "read_text", return_value=json.dumps(images)),
            patch.object(deployment, "raw"),
            patch.object(deployment, "gitops", side_effect=[(base, old)] * 2 + [(sha, images)] * 2),
            patch.object(deployment, "current_deployment", side_effect=[prior, prior, new, new]),
            patch.object(deployment, "healthy", return_value=True),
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
            with self.assertRaisesRegex(SystemExit, "timeout"):
                deployment.run("hotfix")
            rollback.assert_called_once_with("1")
            self.assertEqual(
                promote.call_args_list, [call(base, sha, images), call(sha, base, old)]
            )
            report.assert_called_with(3, "success")
