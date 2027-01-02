# Copyright (c) 2026
import json
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import migrate
from deployment import REGISTRY


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.digest = "sha256:" + "a" * 64
        self.serving = {
            role: "sha256:" + c * 64
            for role, c in zip(("back", "front", "sync"), "bcd", strict=True)
        }
        self.hook = dict(
            name="monori-schema",
            namespace="monori",
            kind="Job",
            hookType="PreSync",
            hookPhase="Succeeded",
            images=[REGISTRY + self.digest],
        )
        self.operation = dict(
            phase="Succeeded", syncResult=dict(revision="commit", resources=[self.hook])
        )
        self.status = dict(
            operationState=self.operation,
            sync={"status": "Synced"},
            health={"status": "Healthy"},
            summary={"images": [REGISTRY + value for value in self.serving.values()]},
            resources=[
                dict(kind="Deployment", name=name, namespace="monori", status="Synced")
                for name in ("monori", "monori-back", "monori-sync")
            ],
        )
        self.app = dict(
            metadata={"name": "monori"}, spec={"project": "default"}, status=self.status
        )

    def receipt(self):
        return migrate.confirmed(self.app, "commit", self.digest, self.serving)

    def test_exact_hook_without_serving_rollout(self):
        self.assertTrue(self.receipt())
        with patch.dict(self.operation["syncResult"], revision="previous"):
            self.assertFalse(self.receipt())
        with patch.dict(self.status, health={"status": "Degraded"}):
            self.assertFalse(self.receipt())
        with patch.dict(self.operation, phase="Running"):
            self.assertFalse(self.receipt())
        with patch.dict(self.operation, phase="Failed"), self.assertRaises(SystemExit):
            self.receipt()
        for change in (
            {"hookPhase": "Failed"},
            {"namespace": "monori-dev"},
            {"images": []},
            {"images": [REGISTRY + self.serving["back"]]},
            {"hookType": "PostSync"},
        ):
            with (
                self.subTest(change=change),
                patch.dict(self.hook, change),
                self.assertRaises(SystemExit),
            ):
                self.receipt()

    def test_restarted_predecessor_requires_healthy_backend_and_current_hook(self):
        with patch.dict(self.operation["syncResult"], revision="restart"):
            self.assertFalse(self.receipt())
            args = (self.app, "restart", self.digest, self.serving)
            with patch.dict(self.status, health={"status": "Degraded"}):
                self.assertFalse(migrate.confirmed(*args))
            with patch.dict(self.status, resources=self.status["resources"][::2]):
                self.assertFalse(migrate.confirmed(*args))
            self.assertTrue(migrate.confirmed(*args))

    def test_no_write_before_approval_and_reconciliation(self):
        with (
            patch.object(migrate, "verify_manifest") as verify,
            patch.object(Path, "read_bytes", return_value=b"{}"),
            patch.object(migrate, "check_run") as guard,
            patch.object(
                migrate, "current_deployment", return_value={"payload": {"mode": "hotfix"}}
            ),
            patch.object(migrate, "submit") as submit,
        ):
            guard.side_effect = SystemExit("No compatibility evidence")
            with self.assertRaisesRegex(SystemExit, "compatibility"):
                migrate.migrate(Path("manifest"))
            verify.assert_called_once_with("verify", Path("manifest"))
            guard.side_effect = None
            with self.assertRaisesRegex(SystemExit, "Reconcile"):
                migrate.migrate(Path("manifest"))
            submit.assert_not_called()

    def test_reuse_requires_exact_schema_tree_and_live_request(self):
        request = dict(base="b" * 40, candidate="c" * 40, run="42", digest=self.digest)
        proof = dict(request=request, tree="a" * 40, catalog_verified=True, commit="f" * 40)
        previous = dict(head_sha=request["candidate"], conclusion="success")
        self.operation["syncResult"]["revision"] = proof["commit"]
        with (
            patch.object(migrate, "raw", return_value=json.dumps(request)) as raw,
            patch.object(migrate, "trusted", return_value=True),
            patch.object(migrate, "api") as api,
            patch.object(migrate, "SCHEMA_REQUEST") as path,
            patch.object(migrate.subprocess, "check_output", return_value=proof["tree"]),
        ):
            path.is_symlink.return_value = False
            path.read_bytes.return_value = json.dumps(request).encode()
            for tree in (proof["tree"], "d" * 40):
                api.side_effect = [
                    previous,
                    {"tree": [{"path": "server", "sha": "f" * 40}]},
                    {"tree": [{"path": "postgres", "sha": tree}]},
                ]
                if tree == proof["tree"]:
                    self.assertEqual(
                        migrate.previous_receipt(request, self.app), (proof["commit"], self.digest)
                    )
                else:
                    self.assertRaises(SystemExit, migrate.previous_receipt, request, self.app)
            api.side_effect = [previous]
            raw.return_value = json.dumps(request | {"digest": self.serving["back"]})
            self.assertRaisesRegex(
                SystemExit, "another schema", migrate.previous_receipt, request, self.app
            )

    def test_submit_with_local_git_remote(self):
        def git(*args):
            return subprocess.check_output(
                ["git", *args], text=True, stderr=subprocess.PIPE
            ).strip()

        release = dict(
            revision="1" * 40,
            base="2" * 40,
            publisher="712",
            images={**self.serving, "back": self.digest},
        )
        with (
            tempfile.TemporaryDirectory() as root,
            chdir(root),
            patch.object(migrate, "check_run") as guard,
        ):
            git("init", "--bare", "remote")
            git("init", "-b", "main", "homelab")
            with chdir("homelab"):
                git("remote", "add", "origin", str(Path(root) / "remote"))
                migrate.SCHEMA_REQUEST.parent.mkdir(parents=True)
                guard.side_effect = SystemExit("canceled")
                with self.assertRaisesRegex(SystemExit, "canceled"):
                    migrate.submit(release)
                self.assertEqual(git("ls-remote", "origin"), "")
                guard.side_effect = None
                commit = migrate.submit(release | {"publisher": "713"})
                self.assertEqual(git("ls-remote", "origin").split()[0], commit)
                self.assertEqual(
                    git("ls-tree", "-r", "--name-only", commit), str(migrate.SCHEMA_REQUEST)
                )
                request = json.loads(migrate.SCHEMA_REQUEST.read_text())
                self.assertEqual(
                    request, dict(base="2" * 40, candidate="1" * 40, run="713", digest=self.digest)
                )
                with self.assertRaisesRegex(SystemExit, "existing schema request"):
                    migrate.submit(release)
                self.assertEqual(git("ls-remote", "origin").split()[0], commit)
