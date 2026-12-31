# Copyright (c) 2026
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publish


class AndroidHandoff(unittest.TestCase):
    def test_only_a_created_release_can_export_its_version(self):
        for flag, fail in [("", False), ("enabled", True), ("enabled", False)]:
            with (
                self.subTest(flag=flag, fail=fail),
                tempfile.TemporaryDirectory() as tmp,
                patch.dict(
                    os.environ,
                    GITHUB_REPOSITORY="test/repo",
                    RELEASE_BUMP="minor",
                    ANDROID_RELEASE=flag,
                    GITHUB_OUTPUT=str(Path(tmp) / "outputs"),
                ),
                patch.object(
                    publish,
                    "run",
                    side_effect=["sha", "v0.0.11", "prev", "prev", "sha", "", "log", "log"],
                ),
                patch.object(publish, "context", return_value=[]),
                patch.object(publish, "summary", return_value="Prior content"),
                patch.object(publish.subprocess, "run") as create,
            ):
                output = Path(tmp) / "outputs"
                if fail:
                    create.side_effect = RuntimeError("Not published")
                    self.assertRaises(RuntimeError, publish.main)
                else:
                    publish.main()
                create.assert_called_once()
                self.assertEqual(create.call_args.args[0][3], "v0.1.0")
                notes = create.call_args.kwargs["input"]
                self.assertIn("Prior content", notes)
                self.assertEqual("android-latest.json" in notes, bool(flag))
                if flag and not fail:
                    self.assertEqual(output.read_text(), "version=0.1.0\n")
                else:
                    self.assertFalse(output.exists())
