# Copyright (c) 2026
from pathlib import Path

import yaml


def test_generated_release_ends_with_one_gitops_commit() -> None:
    root = Path(".github/workflows")
    release = yaml.safe_load((root / "release.yml").read_text())
    assert release["on"] == {"push": {"branches": ["main"]}}
    jobs = release["jobs"]
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    review = graph["flows"]["review"]["nodes"]
    checks = {node for node in review if "BASE" not in graph["operations"][node].get("env", {})}
    checks.remove("build")
    checks.update({"frontend-build", "coverage-full"})
    assert set(jobs) == checks | {"accept", "build", "publish", "promote"}
    assert set(jobs["accept"]["needs"]) == checks
    assert jobs["frontend-build"]["env"]["QG_OPERATION_ID"] == "build"
    coverage = jobs["coverage-full"]["steps"]
    assert {"run": "make coverage"} in coverage
    assert {"run": "make coverage-baseline"} in coverage
    assert any(
        step.get("uses", "").startswith("actions/cache/save@")
        and step["with"]["key"] == "coverage-baseline-v1-${{ github.sha }}"
        for step in coverage
    )
    assert not (root / "quality-graph-push.yml").exists()
    assert not (root / "main-checks.yaml").exists()
    for job, previous in (("build", "accept"), ("publish", "build"), ("promote", "publish")):
        assert jobs[job]["needs"] == [previous]
    actions = [
        step for step in jobs["promote"]["steps"] if "deploy-to-socrat@" in step.get("uses", "")
    ]
    assert len(actions) == 1
    assert set(actions[0]["with"]) == {"images", "token"}
    assert not (root / "publish-image.yml").exists()


def test_mutation_sandbox_delivers_quality_graph() -> None:
    """The release test reads qg.yaml relative to the pytest cwd, which under
    m-back is the mutmut sandbox root, so the sandbox must copy the file.
    """
    script = Path("scripts/mutmut.sh").read_text()
    assert 'cp qg.yaml "$workspace/qg.yaml"' in script
