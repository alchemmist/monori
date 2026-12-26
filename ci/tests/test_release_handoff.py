# Copyright (c) 2026
from pathlib import Path

import yaml

ROOT = Path(".github/workflows")


def test_main_runs_review_graph_before_building_images() -> None:
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    assert main["on"] == {"push": {"branches": ["main"]}}
    jobs = main["jobs"]
    assert set(jobs) == set(review) | {"accept", "image"}
    for node, check in review.items():
        assert jobs[node].get("needs") == check.get("needs")
        operation = "coverage-full" if node == "coverage" else check["env"]["QG_OPERATION_ID"]
        assert jobs[node]["env"]["QG_OPERATION_ID"] == operation
        if "BASE" in check["env"] and node != "coverage":
            assert "github.event.before" in jobs[node]["env"]["BASE"]
    assert set(jobs["accept"]["needs"]) == set(review)
    assert jobs["image"]["needs"] == ["accept"]
    coverage = jobs["coverage"]["steps"]
    assert {"run": "make coverage"} in coverage
    assert {"run": "make coverage-baseline"} in coverage
    assert any(
        step.get("uses", "").startswith("actions/cache/save@")
        and step["with"]["key"] == "coverage-baseline-v1-${{ github.sha }}"
        for step in coverage
    )


def test_release_consumes_images_from_successful_main_run() -> None:
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert release["on"]["workflow_run"] == {
        "workflows": [main["name"]],
        "branches": ["main"],
        "types": ["completed"],
    }
    jobs = release["jobs"]
    publish = jobs["publish"]
    assert "workflow_run.conclusion == 'success'" in publish["if"]
    assert "workflow_run.event == 'push'" in publish["if"]
    assert "workflow_run.head_repository.full_name == github.repository" in publish["if"]
    checkout, download = publish["steps"][:2]
    sha = "${{ github.event.workflow_run.head_sha }}"
    assert checkout["with"]["ref"] == sha
    assert download["with"]["run-id"] == "${{ github.event.workflow_run.id }}"
    assert download["with"]["name"] == f"images-{sha}"
    assert jobs["promote"]["needs"] == "publish"
    assert jobs["github-release"]["needs"] == "promote"
    actions = [
        step for step in jobs["promote"]["steps"] if "deploy-to-socrat@" in step.get("uses", "")
    ]
    assert len(actions) == 1
    assert set(actions[0]["with"]) == {"images", "token"}
