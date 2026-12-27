# Copyright (c) 2026
import unittest
from copy import deepcopy

from deployment import REGISTRY
from observe_stage import ROLES, observation


class StageObservationTest(unittest.TestCase):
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
