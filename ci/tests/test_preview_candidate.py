# Copyright (c) 2026
from pathlib import Path

import pytest
import yaml
from pydantic import TypeAdapter

from monori.ci.lib.flaky_tests import SubprocessExecutor
from monori.ci.quality_graph.checks.e2e_target import Candidate, Images

SHA = "b" * 40
DIGEST = "sha256:" + "a" * 64
WORKFLOW = Path(".github/workflows/pr-beta.yml")


def publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    digest: str,
    final_head: str,
    *,
    failure: str = "",
) -> tuple[int | None, int]:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["publish"]["steps"]
    command: str = next(step["run"] for step in steps if "manifest digest" in step.get("run", ""))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("PR", "824")
    monkeypatch.setenv("SHA", SHA)
    monkeypatch.setenv("GITHUB_REPOSITORY", "alchemmist/monori")
    monkeypatch.setenv("DIGEST", digest)
    monkeypatch.setenv("INITIAL_HEAD", final_head if failure == "superseded" else SHA)
    monkeypatch.setenv("FINAL_HEAD", final_head)
    monkeypatch.setenv("FAILURE", failure)
    client = tmp_path / "regctl"
    client.write_text(
        "#!/bin/bash\n"
        'case "$1 $2" in\n'
        '  "registry login") cat >/dev/null ;;\n'
        '  "registry set") exit 0 ;;\n'
        '  "image import") echo "$3" >> imported; [[ "$FAILURE" != import ]] ;;\n'
        '  "manifest digest") echo "$3" > resolved\n'
        '    if [[ "$FAILURE" == digest && ! -f retried ]]; then exit 1; fi\n'
        '    echo "$DIGEST" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    client.chmod(0o700)
    stub = (
        'gh() { if [[ -f imported ]]; then echo "$FINAL_HEAD"; else echo "$INITIAL_HEAD"; fi; }\n'
        "sleep() { touch retried; }\n"
        "USERNAME=unused PASSWORD=unused\n"
    )
    result = SubprocessExecutor().run(
        ("bash", "-eo", "pipefail", "-c", stub + command), str(tmp_path), 10
    )
    target = f"harbor.socrat.alchemmist.xyz/monori-beta/monori-pr-824:{SHA}"
    if failure == "superseded":
        assert not (tmp_path / "imported").exists()
        return result.returncode, 0
    imports = (tmp_path / "imported").read_text().splitlines()
    assert set(imports) == {target}
    if failure == "import":
        assert not (tmp_path / "resolved").exists()
    else:
        assert (tmp_path / "resolved").read_text().strip() == target
    return result.returncode, len(imports)


def test_preview_artifact_matches_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert publish(tmp_path, monkeypatch, DIGEST, SHA) == (0, 1)
    path = tmp_path / "candidate.json"
    candidate = TypeAdapter(Candidate).validate_json(path.read_bytes())
    assert candidate.origin() == "https://monori-pr-824.kosm.socrat.alchemmist.xyz"
    assert candidate.revision == SHA
    assert candidate.images == Images(front=DIGEST, back=DIGEST, sync=DIGEST)


@pytest.mark.parametrize(
    ("digest", "head"),
    [
        ("", SHA),
        (" ", SHA),
        ("latest", SHA),
        (DIGEST + "\nextra", SHA),
        (DIGEST, "invalid"),
        (DIGEST, ""),
    ],
)
def test_no_evidence_for_invalid_digest_or_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, digest: str, head: str
) -> None:
    assert publish(tmp_path, monkeypatch, digest, head) == (1, 1)
    assert not (tmp_path / "candidate.json").exists()


@pytest.mark.parametrize(("failure", "attempts"), [("superseded", 0), ("", 1)])
def test_superseded_preview_stops_before_upload_and_rollout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, attempts: int
) -> None:
    assert publish(tmp_path, monkeypatch, DIGEST, "c" * 40, failure=failure) == (0, attempts)
    assert not (tmp_path / "candidate.json").exists()
    assert (tmp_path / "output").read_text() == "superseded=true\n"
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    upload = next(s for s in jobs["publish"]["steps"] if s.get("id") == "candidate")
    assert upload["if"] == "steps.publish.outputs.superseded != 'true'"
    assert "&& needs.publish.outputs.candidate != ''" in jobs["rollout"]["if"]


@pytest.mark.parametrize(("head", "attempts"), [(SHA, 3), ("c" * 40, 1)])
def test_failed_import_retries_only_for_current_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, head: str, attempts: int
) -> None:
    assert publish(tmp_path, monkeypatch, DIGEST, head, failure="import") == (1, attempts)
    assert not (tmp_path / "candidate.json").exists()


@pytest.mark.parametrize(("head", "attempts"), [(SHA, 2), ("c" * 40, 1)])
def test_digest_lookup_retry_rechecks_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, head: str, attempts: int
) -> None:
    result = publish(tmp_path, monkeypatch, DIGEST, head, failure="digest")
    assert result == (int(head != SHA), attempts)
    assert (tmp_path / "candidate.json").exists() == (head == SHA)
