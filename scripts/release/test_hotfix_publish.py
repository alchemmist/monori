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

    def test_only_transient_import_failures_mark_release_for_retry(self):
        stub = self.root / "regctl"
        stub.write_text(
            stub.read_text().replace(
                '    echo "$4" >> calls',
                "    if [[ -n \"$MIXED\" && \"$4\" == back.tar ]]; then echo 'denied' >&2; exit 1; fi\n    echo 'upload: 503 Service Unavailable' >&2; exit 1",
            )
        )
        marker = self.root / "outputs"
        for mixed, args, expected in (
            ("", ["--release"], True),
            ("yes", ["--release"], False),
            ("", [], False),
        ):
            marker.write_text("")
            result = subprocess.run(
                ["bash", str(SCRIPT), *args],
                cwd=self.root,
                env=dict(self.env, GITHUB_OUTPUT=str(marker), MIXED=mixed),
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(), "transient=true\n" if expected else "")

    def test_mirror_failure_rejects_mixed_unknown_and_auth_errors(self):
        stub = self.root / "skopeo"
        stub.write_text('#!/bin/bash\necho "$ERROR" >&2\nexit 1\n')
        stub.chmod(0o755)
        (self.root / "SHA256SUMS").write_bytes(
            subprocess.check_output(["sha256sum", "front.tar"], cwd=self.root)
        )
        marker = self.root / "outputs"
        for error, transient in (
            ("copy: connection reset by peer", True),
            ('time=now level=fatal msg="upload: 502 Bad Gateway"', True),
            ("invalid digest", False),
            ("401 unauthorized: 503 Service Unavailable", False),
            ("invalid\ncopy: i/o timeout", False),
            ("unknown", False),
        ):
            marker.write_text("")
            result = subprocess.run(
                ["bash", str(SCRIPT.with_name("publish-images.sh")), "."],
                cwd=self.root,
                env=dict(
                    self.env, GITHUB_OUTPUT=str(marker), GITHUB_SHA=self.env["SHA"], ERROR=error
                ),
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(), "transient=true\n" if transient else "", error)

    def test_release_retries_only_verified_transport_failures(self):
        images = self.root / "images"
        images.mkdir()
        (images / "front.tar").write_bytes(b"fixture")
        (images / "SHA256SUMS").write_bytes(
            subprocess.check_output(["sha256sum", "front.tar"], cwd=images)
        )
        probe = self.root / "scripts/release/train.py"
        probe.parent.mkdir(parents=True)
        probe.write_text("""import os, sys
assert sys.argv[1:] == ["retry"] and os.environ["GH_TOKEN"] == "fixture"
assert "PASSWORD" not in os.environ
sys.exit(int(os.environ["STALE"]))
""")
        writer = self.root / "writer"
        writer.write_text("""set -eu
[[ -z ${GH_TOKEN:-} ]]
echo call >> calls
if [[ $(wc -l < calls) -ge $SUCCESS_AT ]]; then exit 0; fi
if [[ $TRANSIENT == yes ]]; then echo transient=true >> "$GITHUB_OUTPUT"; fi
exit 1
""")
        for transient, stale, success_at, count, ok in (
            ("yes", 0, 1, 1, True),
            ("yes", 0, 3, 3, True),
            ("yes", 0, 4, 3, False),
            ("no", 0, 2, 1, False),
            ("yes", 1, 2, 1, False),
            ("tamper", 0, 2, 1, False),
        ):
            if transient == "tamper":
                (images / "front.tar").write_bytes(b"changed")
                transient = "yes"
            calls = self.root / "calls"
            calls.write_text("")
            env = dict(
                self.env,
                GITHUB_WORKSPACE=str(self.root),
                RUNNER_TEMP=str(self.root),
                GH_TOKEN="fixture",
                TRANSIENT=transient,
                STALE=str(stale),
                SUCCESS_AT=str(success_at),
            )
            result = subprocess.run(
                ["bash", str(SCRIPT.with_name("retry-publication.sh")), "bash", str(writer)],
                cwd=self.root,
                env=env,
                capture_output=True,
            )
            self.assertEqual(result.returncode == 0, ok, result.stderr)
            self.assertEqual(len(calls.read_text().splitlines()), count)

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
