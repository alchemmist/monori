# Copyright (c) 2026
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import candidate
from train import gitops


class ReleaseManifestTest(unittest.TestCase):
    def setUp(self):
        environment = {
            "TRAIN_ID": "10",
            "ARCHIVE_ID": "11",
            "ARCHIVE_DIGEST": "sha256:" + "1" * 64,
            "GITHUB_RUN_ID": "20",
            "GITHUB_RUN_ATTEMPT": "1",
            "BASE_SHA": "a" * 40,
            "SOURCE_SHA": "b" * 40,
        }
        self.enterContext(patch.dict(os.environ, environment, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.images = {
            name: "sha256:" + char * 64
            for name, char in zip(("front", "back", "sync"), "def", strict=True)
        }
        (self.root / "images.json").write_text(json.dumps(self.images))
        candidate.main("seal", self.root)
        self.record = json.loads((self.root / "release.json").read_bytes())

    def test_identity_and_reuse(self):
        candidate.main("verify", self.root)
        with self.assertRaises(FileExistsError):
            candidate.main("seal", self.root)
        for field in list(os.environ):
            with (
                self.subTest(field=field),
                patch.dict(os.environ, {field: "99"}),
                self.assertRaises(SystemExit),
            ):
                candidate.main("verify", self.root)
        with patch.dict(os.environ, GITHUB_RUN_ATTEMPT="2", PUBLISH_ATTEMPT="1"):
            candidate.main("verify", self.root)

    def test_digest_swap(self):
        self.images["back"], self.images["sync"] = self.images["sync"], self.images["back"]
        (self.root / "images.json").write_text(json.dumps(self.images))
        with self.assertRaises(SystemExit):
            candidate.main("verify", self.root)

    def test_immutable_stage_pins(self):
        values = "---\nreleaseStage: dev\nhost: dev.monori.alchemmist.xyz\nimages:\n" + "".join(
            f"  {name}:\n    repository: harbor.socrat.alchemmist.xyz/monori/monori\n"
            f"    tag: {'a' * 40}\n    digest: sha256:{'0' * 64}\n"
            for name in self.images
        )
        result = candidate.render("dev", values, self.record)
        self.assertEqual(gitops(result), ("b" * 40, self.images))
        self.assertEqual(candidate.render("dev", result, self.record), result)
        self.assertIn("host: dev.monori.alchemmist.xyz", result)
        for stage in ("production", "prestable"):
            with self.assertRaises(SystemExit):
                candidate.render(stage, values, self.record)
