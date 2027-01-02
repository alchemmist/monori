# Copyright (c) 2026
import json
from pathlib import Path
from time import time_ns

import pytest
import yaml
from pydantic import TypeAdapter

from monori.ci.lib.flaky_tests import ProcessResult, SubprocessExecutor
from monori.ci.quality_graph.checks.e2e_target import Candidate, Images, Rollout, verify

SHA = "b" * 40
DIGEST = "sha256:" + "a" * 64
IMAGES = Images(front=DIGEST, back=DIGEST, sync=DIGEST)
CANDIDATE = Candidate(target="pr-beta", pr=824, revision=SHA, images=IMAGES)
STUB = r"""
sleep() { touch retry; }
curl() {
  [[ "$1" == -q ]] || return 1
  while [[ $# -gt 1 ]]; do
    case "$1" in
      -o) output="$2"; shift ;;
      -L|--location) return 1 ;;
    esac
    shift
  done
  case "$1" in
    https://monori-rollout-status.kosm.socrat.alchemmist.xyz/status/monori-pr-824)
      if [[ "$MODE" == retry && ! -f retry ]]; then return 1; fi
      cp status "$output" ;;
    https://monori-pr-824.kosm.socrat.alchemmist.xyz/beta-revision.txt\?probe=*)
      cp revision "$output" ;;
    *) return 1 ;;
  esac
  if [[ "$MODE" == redirect ]]; then echo 302; else echo 200; fi
}
source "$1" "$4"
"""


def observe(tmp_path: Path, mode: str) -> ProcessResult:
    sample = time_ns() // 1_000_000
    sample += {"expired": -60000, "future": 60000}.get(mode, 0)
    status = {
        "sha": SHA if mode != "stale" else "e" * 40,
        "ready": mode != "unready",
        "argoSync": "OutOfSync" if mode == "sync" else "Synced",
        "argoHealth": "Degraded" if mode == "health" else "Healthy",
        "workload": None
        if mode == "missing"
        else {
            "digest": DIGEST if mode != "wrong-image" else "sha256:" + "c" * 64,
            "generation": "generation-1",
            "sample": sample,
        },
    }
    (tmp_path / "status").write_text(json.dumps(status))
    (tmp_path / "revision").write_text(("d" * 40 if mode == "cdn" else SHA) + "\n")
    script = Path("scripts/observe-preview.sh").resolve()
    return SubprocessExecutor().run(
        (
            "bash",
            "-c",
            'PR=824 SHA="$2" MODE="$3"\n' + STUB,
            "test",
            str(script),
            SHA,
            mode,
            str(sample if mode == "cached" else 0),
        ),
        str(tmp_path),
        10,
    )


def test_fresh_preview_evidence_after_transient_error(tmp_path: Path) -> None:
    result = observe(tmp_path, "retry")
    assert result.returncode == 0, result.output
    rollout = TypeAdapter(Rollout).validate_json(result.output)
    assert verify(CANDIDATE, rollout) == CANDIDATE.origin()
    assert rollout.generation == "generation-1"


def test_digest_is_independent_of_candidate(tmp_path: Path) -> None:
    result = observe(tmp_path, "wrong-image")
    assert result.returncode == 0, result.output
    with pytest.raises(ValueError, match="digest"):
        verify(CANDIDATE, TypeAdapter(Rollout).validate_json(result.output))


@pytest.mark.parametrize(
    "mode",
    [
        "cached",
        "expired",
        "future",
        "missing",
        "health",
        "sync",
        "unready",
        "stale",
        "cdn",
        "redirect",
    ],
)
def test_no_observation_on_inconsistent_or_missing_evidence(tmp_path: Path, mode: str) -> None:
    result = observe(tmp_path, mode)
    assert result.returncode == 1
    assert (
        result.output.strip() == "No fresh, healthy Kosm observation matching the public revision"
    )


def test_advisory_job_uses_trusted_code_and_exact_publisher_artifact() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/pr-beta.yml").read_text())
    jobs = workflow["jobs"]
    job = jobs["evidence"]
    assert job["needs"] == ["source", "publish", "rollout"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert "environment" not in job
    assert not job.get("continue-on-error", False)
    assert job["strategy"] == {"fail-fast": False, "matrix": {"shard": [1, 2]}}
    assert jobs["report"]["permissions"] == {"pull-requests": "read", "statuses": "write"}
    assert jobs["report"]["env"]["OUTCOME"] == "${{ needs.evidence.result }}"
    assert "evidence" in jobs["report"]["needs"]
    assert jobs["publish"]["outputs"]["candidate"] == "${{ steps.candidate.outputs.artifact-id }}"
    actions = {step["uses"].split("@")[0]: step["with"] for step in job["steps"] if "uses" in step}
    assert actions["actions/checkout"] == {"ref": "${{ github.sha }}", "persist-credentials": False}
    assert (
        actions["actions/download-artifact"]["artifact-ids"]
        == "${{ needs.publish.outputs.candidate }}"
    )
    assert actions["actions/upload-artifact"]["path"].splitlines() == [
        "${{ runner.temp }}/before.json",
        "${{ runner.temp }}/after.json",
    ]
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert (
        commands.index("--admit")
        < commands.index("scripts/run-e2e-shard.sh")
        < commands.index("--accept")
    )
    assert commands.index("--accept") < commands.rindex("gh api")


@pytest.mark.parametrize(
    ("target", "url", "accepted"),
    [
        ("pr-beta", CANDIDATE.origin(), True),
        ("dev", "https://dev.monori.alchemmist.xyz", True),
        ("dev", "https://monori.alchemmist.xyz", False),
        ("dev", "https://prestable.monori.alchemmist.xyz", False),
        ("pr-beta", "https://monori-pr-825.kosm.socrat.alchemmist.xyz", False),
        ("dev", CANDIDATE.origin(), False),
        ("prestable", "https://dev.monori.alchemmist.xyz", False),
    ],
)
def test_shared_shard_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, url: str, *, accepted: bool
) -> None:
    browser = tmp_path / "browser/node_modules/.bin/playwright"
    browser.parent.mkdir(parents=True)
    browser.write_text(
        '#!/bin/bash\nset -eu\n[[ -z "${GH_TOKEN:-}${MONORI_DATABASE_URL:-}" ]]\n'
        "if [[ $E2E_BASE_URL == https://dev.monori.alchemmist.xyz ]]; then\n"
        "  [[ $DEV_BROWSER_COOKIE =~ ^[0-9a-f]{64}$ ]]\n"
        "else [[ -z ${DEV_BROWSER_COOKIE:-} ]]; fi\n"
        'echo "$E2E_BASE_URL $E2E_NAMESPACE $*"\n'
    )
    browser.chmod(0o700)
    for key, value in {
        "GH_TOKEN": "must-not-reach-browser",
        "MONORI_DATABASE_URL": "must-not-reach-browser",
        "PR": "824",
        "E2E_TARGET": target,
        "DEV_BROWSER_COOKIE": "d" * 64,
        "E2E_BASE_URL": url,
        "SHARD": "2",
        "GITHUB_RUN_ID": "216",
        "GITHUB_RUN_ATTEMPT": "3",
        "RUNNER_TEMP": str(tmp_path),
    }.items():
        monkeypatch.setenv(key, value)
    result = SubprocessExecutor().run(("bash", "scripts/run-e2e-shard.sh"), str(Path.cwd()), 10)
    assert result.returncode == (0 if accepted else 1)
    if accepted:
        assert (
            result.output.strip() == f"{url} 216-3-2 test --shard=2/2 --workers=2 "
            "--reporter=list,./e2e-report.mjs --trace=off"
        )


@pytest.mark.parametrize(
    ("workflow", "job_name"), [("pr-beta", "evidence"), ("github-release", "dev-browser")]
)
def test_shard_report_is_scoped_to_a_single_sanitized_file(workflow: str, job_name: str) -> None:
    workflow_path = Path(f".github/workflows/{workflow}.yml")
    steps = yaml.safe_load(workflow_path.read_text())["jobs"][job_name]["steps"]
    [browser] = [step for step in steps if step.get("id") == "browser"]
    [report] = [
        step
        for step in steps
        if step.get("with", {}).get("path") == "${{ runner.temp }}/browser/shard-report.json"
    ]
    assert steps.index(browser) < steps.index(report)
    assert report["uses"].startswith("actions/upload-artifact@")
    assert report["if"] == "${{ !cancelled() && steps.browser.outcome != 'skipped' }}"
    assert report["with"]["if-no-files-found"] == "error"
    assert all(
        key in report["with"]["name"]
        for key in ("github.run_id", "github.run_attempt", "matrix.shard")
    )
