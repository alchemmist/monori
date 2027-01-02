# Copyright (c) 2026
import json
import unittest
import urllib.error
from copy import deepcopy

from deployment import REGISTRY
from unittest.mock import patch

from observe_stage import ROLES, collect, observation, verified_sample, verify_replicas, verify_source


class StageObservationTest(unittest.TestCase):
    @patch("observe_stage.time.sleep")
    @patch("observe_stage.collect")
    def test_read_timeout_discards_the_incomplete_sample(self, read, sleep):
        read.side_effect = [urllib.error.URLError(TimeoutError()), {"sample": 2}]
        self.assertEqual(verified_sample("dev", {}, self.values), {"sample": 2})
        self.assertEqual(read.call_count, 2)
        sleep.assert_called_once_with(3)

    @patch("observe_stage.time.sleep")
    @patch("observe_stage.collect")
    def test_sample_retries_are_bounded_and_fail_closed(self, read, sleep):
        for error, attempts in [
            (TimeoutError(), 3),
            (urllib.error.HTTPError("", 503, "", {}, None), 3),
            (urllib.error.HTTPError("", 403, "", {}, None), 1),
            (urllib.error.URLError("certificate failure"), 1),
            (SystemExit("stale"), 1),
        ]:
            with self.subTest(error=error):
                read.reset_mock()
                read.side_effect = error
                self.assertRaises(type(error), verified_sample, "dev", {}, self.values)
                self.assertEqual(read.call_count, attempts)

    def setUp(self):
        self.sha = "a" * 40
        self.images = {role: "sha256:" + str(i) * 64 for i, role in enumerate(ROLES.values())}
        self.values = "images:\n" + "".join(
            f"  {role}:\n    repository: {REGISTRY[:-1]}\n    tag: {self.sha}\n    digest: {digest}\n"
            for role, digest in self.images.items()
        )
        self.app = {
            "metadata": {"name": "monori-dev", "uid": "app-1"},
            "spec": {"destination": {"namespace": "monori-dev"}},
            "status": {"sync": {"status": "Synced"}, "health": {"status": "Healthy"}},
        }
        self.pods = [
            {
                "metadata": {"uid": name, "labels": {"app": name}, "namespace": "monori-dev"},
                "status": {
                    "conditions": [{"type": "Ready", "status": "True"}],
                    "containerStatuses": [
                        {
                            "name": role,
                            "ready": True,
                            "imageID": REGISTRY + self.images[role],
                            "containerID": "runtime",
                        }
                    ],
                },
            }
            for name, role in ROLES.items()
        ]

    def check(self, stage="dev"):
        return observation(
            stage,
            {"revision": self.sha, "images": self.images},
            self.app,
            self.pods,
            (self.sha + "\n").encode(),
            self.values,
            100,
        )

    def test_order_and_restarts(self):
        before = self.check()
        self.assertEqual(before["images"], self.images)
        self.pods.reverse()
        self.assertEqual(self.check(), before)
        self.pods[0]["metadata"]["uid"] = "replacement"
        self.assertNotEqual(self.check()["generation"], before["generation"])

    def test_mixed_or_duplicate(self):
        self.pods.append(deepcopy(self.pods[-1]))
        with self.assertRaises(SystemExit):
            self.check()
        self.pods.pop()
        self.pods[0]["status"]["containerStatuses"][0]["imageID"] = REGISTRY + self.images["back"]
        with self.assertRaises(SystemExit):
            self.check()
        self.pods.pop(0)
        with self.assertRaises(SystemExit):
            self.check()

    def test_no_production_or_wrong_namespace(self):
        for stage in ("production", "prestable"):
            with self.assertRaises(SystemExit):
                self.check(stage)
        self.app["status"]["health"]["status"] = "Degraded"
        with self.assertRaises(SystemExit):
            self.check()

    def test_partial_tree_cannot_hide_a_second_replica(self):
        deployments = {
            name: {
                "metadata": {"name": name, "namespace": "monori-dev", "generation": 1},
                "spec": {"replicas": 1},
                "status": dict(
                    observedGeneration=1,
                    replicas=1,
                    updatedReplicas=1,
                    readyReplicas=1,
                    availableReplicas=1,
                ),
            }
            for name in ROLES
        }
        verify_replicas("monori-dev", deployments, self.pods)
        back = deployments["monori-back"]
        back["spec"]["replicas"] = 2
        for key in ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas"):
            back["status"][key] = 2
        with self.assertRaisesRegex(SystemExit, "monori-back"):
            verify_replicas("monori-dev", deployments, self.pods)
        self.pods.append(deepcopy(self.pods[1]))
        with self.assertRaisesRegex(SystemExit, "Duplicate pod UID"):
            verify_replicas("monori-dev", deployments, self.pods)
        self.pods[-1]["metadata"]["uid"] = "second-backend"
        verify_replicas("monori-dev", deployments, self.pods)
        back["metadata"]["generation"] = 2
        with self.assertRaisesRegex(SystemExit, "monori-back"):
            verify_replicas("monori-dev", deployments, self.pods)

    @patch.dict("os.environ", {"STAGE_ARGO_TOKEN": "test"})
    def test_progressing_app_does_not_fetch_resources(self):
        self.app["status"]["health"]["status"] = "Progressing"
        with patch("observe_stage.urllib.request.build_opener") as opener:
            request = opener.return_value.open
            request.return_value.__enter__.return_value.read.return_value = json.dumps(self.app)
            with self.assertRaisesRegex(SystemExit, "not healthy"):
                collect("dev", {}, self.values)
            self.assertEqual(request.call_count, 1)

    def test_source_pins_at_exact_argo_revision(self):
        source = {
            "repoURL": "https://github.com/alchemmist/homelab.git",
            "targetRevision": "main",
            "path": "charts/monori",
            "helm": {
                "releaseName": "monori-dev",
                "valueFiles": ["../../deploy/monori/stages/dev.yaml"],
            },
        }
        self.app["spec"]["source"] = source
        self.app["status"]["sync"]["revision"] = "d" * 40
        with patch("observe_stage.urllib.request.build_opener") as opener:
            request = opener.return_value.open
            read = request.return_value.__enter__.return_value.read
            read.return_value = self.values.encode()
            verify_source("dev", self.app, self.values)
            self.assertIn("d" * 40, request.call_args.args[0])
            read.return_value = b"stale"
            with self.assertRaisesRegex(SystemExit, "Stale Argo"):
                verify_source("dev", self.app, self.values)
            source["helm"]["parameters"] = [{"name": "images.back.tag", "value": "other"}]
            with self.assertRaisesRegex(SystemExit, "overrides"):
                verify_source("dev", self.app, self.values)
