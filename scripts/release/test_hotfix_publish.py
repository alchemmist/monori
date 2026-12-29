# Copyright (c) 2026
"""Exercise the publisher without Docker, registry credentials or network access."""

import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("publish-hotfix.sh")


class HotfixPublishTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(
            os.environ,
            PATH=f"{self.root}:{os.environ['PATH']}",
            SHA="a" * 40,
            GITHUB_RUN_ID="42",
            USERNAME="test",
            PASSWORD="test",
            GITHUB_STEP_SUMMARY="summary",
        )
        stub = self.root / "regctl"
        stub.write_text(
            "#!/bin/bash"
            """
set -eu
case "$1 $2" in
  'registry set') [[ "$4 $5 $6 $7 $8" == '--blob-max 4194304 --blob-chunk 4194304 --skip-check' ]] ;;
  'registry login') cat >/dev/null ;;
  'image digest') [[ -f "${3##*:}" ]] && echo "sha256:${3##*-}" ;;
  'image import')
    echo "$4" >> calls
    if [[ "$4" == "${FAIL_ARCHIVE:-}" ]]; then exit 1; fi
    if [[ "$4" == sync.tar && ! -e interrupted ]]; then
      touch interrupted; echo '499 Client Closed Request' >&2; exit 1; fi
    touch "${3##*:}" ;;
  'image inspect') printf '{"os":"linux","architecture":"amd64","config":{"Labels":{"org.opencontainers.image.revision":"%s"}}}' "$SHA" ;;
  *) exit 2 ;;
esac
"""
        )
        stub.chmod(0o755)
        sleep = self.root / "sleep"
        sleep.write_text("#!/bin/bash\\nexit 0\\n")
        sleep.chmod(0o755)
        for n, role in enumerate(("front", "back", "sync")):
            data = json.dumps({"manifests": [{"digest": "sha256:" + str(n) * 64}]}).encode()
            with tarfile.open(self.root / f"{role}.tar", "w") as archive:
                item = tarfile.TarInfo("index.json")
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))

    def publish(self):
        return subprocess.run(
            ["bash", str(SCRIPT)], cwd=self.root, env=self.env, capture_output=True, text=True
        )

    def test_interruption_then_partial_rerun(self):
        for _ in range(2):
            result = self.publish()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual(
            (self.root / "calls").read_text().splitlines(),
            ["sync.tar", "sync.tar", "back.tar", "front.tar"],
        )
        self.assertEqual(
            set(json.loads((self.root / "images.json").read_text())), {"front", "back", "sync"}
        )

    def test_release_writes_only_immutable_harbor_evidence(self):
        stub = self.root / "regctl"
        stub.write_text(
            stub.read_text()
            .replace('echo "sha256:${3##*-}"', 'cat "${3##*:}"')
            .replace('touch "${3##*:}"', 'cat "${4%.tar}.digest" > "${3##*:}"')
        )
        result = subprocess.run(
            ["bash", str(SCRIPT), "--release"], cwd=self.root, env=self.env, capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "images.json").exists())
        digests = json.loads((self.root / "harbor.json").read_text())
        for role in ("front", "back", "sync"):
            tag = self.root / f"{role}-{self.env['SHA']}"
            self.assertEqual(tag.read_text().strip(), digests[role])

    def test_failed_worker_blocks_pins(self):
        self.env["FAIL_ARCHIVE"] = "back.tar"
        result = self.publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not publish and verify back", result.stderr)
        self.assertFalse((self.root / "images.json").exists())

    def test_missing_archive_before_publication(self):
        (self.root / "sync.tar").unlink()
        result = self.publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing sync.tar", result.stderr)
        self.assertFalse((self.root / "calls").exists())
