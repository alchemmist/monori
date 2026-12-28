# Copyright (c) 2026
import unittest
from copy import deepcopy
from unittest.mock import patch

import deployment
from audit_endpoints import SERVICES, audit


class ProductionSmokeTest(unittest.TestCase):
    def test_revision_requires_exact_public_body(self):
        sha = "b" * 40
        with patch.object(deployment.urllib.request, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            for body in (b"<html>", b"a" * 40 + b"\n", sha.encode()):
                response.read.return_value = body
                self.assertFalse(deployment.public_revision(sha))
            response.read.return_value = (sha + "\n").encode()
            self.assertTrue(deployment.public_revision(sha))
            response.status = 206
            self.assertFalse(deployment.public_revision(sha))

    def test_all_serving_replicas_must_match(self):
        resources = []
        images = {}
        for service, role in SERVICES.items():
            images[role] = "sha256:" + str(len(images)) * 64
            ref = {"kind": "Pod", "namespace": "monori", "uid": role}
            container = {"name": role, "ready": True, "imageID": deployment.REGISTRY + images[role]}
            resources.append(
                {"kind": "Pod", "metadata": ref, "status": {"containerStatuses": [container]}}
            )
            resources.append(
                {
                    "kind": "EndpointSlice",
                    "metadata": {
                        "namespace": "monori",
                        "labels": {"kubernetes.io/service-name": service},
                    },
                    "endpoints": [{"conditions": {"ready": True}, "targetRef": ref}],
                }
            )
        with self.assertRaises(SystemExit):
            audit(resources[:-1], images)
        pod, endpoints = deepcopy(resources[:2])
        pod["metadata"]["uid"] = "extra"
        resources.extend([pod, endpoints])
        self.assertEqual(audit(resources, images), {"front": 2, "back": 1, "sync": 1})
        pod["status"]["containerStatuses"][0]["imageID"] = deployment.REGISTRY + images["back"]
        with self.assertRaises(SystemExit):
            audit(resources, images)
