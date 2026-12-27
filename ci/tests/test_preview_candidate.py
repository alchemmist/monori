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
    expected_exit: int,
) -> Path:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["publish"]["steps"]
    command: str = next(step["run"] for step in steps if "manifest digest" in step.get("run", ""))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("PR", "824")
    monkeypatch.setenv("SHA", SHA)
    monkeypatch.setenv("GITHUB_REPOSITORY", "alchemmist/monori")
    monkeypatch.setenv("DIGEST", digest)
    monkeypatch.setenv("FINAL_HEAD", final_head)
    client = tmp_path / "regctl"
    client.write_text(
        "#!/bin/bash\n"
        'case "$1 $2" in\n'
        '  "registry login") cat >/dev/null ;;\n'
        '  "registry set") exit 0 ;;\n'
        '  "image import") echo "$3" > imported ;;\n'
        '  "manifest digest") echo "$3" > resolved; echo "$DIGEST" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    client.chmod(0o700)
    stub = (
        'gh() { if [[ -f imported ]]; then echo "$FINAL_HEAD"; else echo "$SHA"; fi; }\n'
        "sleep() { return 1; }\n"
        "USERNAME=unused PASSWORD=unused\n"
    )
    result = SubprocessExecutor().run(
        ("bash", "-eo", "pipefail", "-c", stub + command), str(tmp_path), 10
    )
    target = f"harbor.socrat.alchemmist.xyz/monori-beta/monori-pr-824:{SHA}"
    assert (tmp_path / "imported").read_text().strip() == target
    assert (tmp_path / "resolved").read_text().strip() == target
    assert result.returncode == expected_exit, result.output
    return tmp_path / "candidate.json"


def test_preview_artifact_matches_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = publish(tmp_path, monkeypatch, DIGEST, SHA, expected_exit=0)
    candidate = TypeAdapter(Candidate).validate_json(path.read_bytes())
    assert candidate.origin() == "https://monori-pr-824.kosm.socrat.alchemmist.xyz"
    assert candidate.revision == SHA
    assert candidate.images == Images(front=DIGEST, back=DIGEST, sync=DIGEST)


@pytest.mark.parametrize(
    ("digest", "head"),
    [("latest", SHA), (DIGEST + "\nextra", SHA), (DIGEST, "c" * 40), (DIGEST, "")],
)
def test_no_evidence_for_invalid_digest_or_superseded_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, digest: str, head: str
) -> None:
    assert not publish(tmp_path, monkeypatch, digest, head, expected_exit=1).exists()
