# Copyright (c) 2026
from pathlib import Path

import yaml

ROOT = Path(".github/workflows")


def test_main_runs_review_graph_before_building_images() -> None:
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    assert main["on"] == {"push": {"branches": ["main"]}}
    jobs = main["jobs"]
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    review_flow = graph["flows"]["review"]
    release_flow = graph["flows"]["release"]
    assert review_flow["dag"] == "quality"
    assert release_flow["dag"] == "production"
    assert review_flow["selection"] == "selective"
    assert release_flow["selection"] == "full"
    assert release_flow["nodes"]["accept"]["after-required"] is True
    checks = {name for name, job in review.items() if "QG_OPERATION_ID" in job.get("env", {})}
    assert review.keys() - checks == {"qg_paths"}
    assert "browser-changed" in review["qg_paths"]["outputs"]
    assert set(jobs) == checks | {"frontend-budgets", "coverage-full", "accept", "image"}
    assert {node for node, job in jobs.items() if not job.get("needs")} == {"workflow-graph"}
    for node in checks:
        check = review[node]
        assert jobs[node]["env"]["QG_OPERATION_ID"] == check["env"]["QG_OPERATION_ID"]
        if "BASE" in check["env"]:
            assert "github.event.before" in jobs[node]["env"]["BASE"]
    producers = {
        step["with"]["name"]: node
        for node in checks
        for step in jobs[node]["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    }
    for node in checks - {"workflow-graph"}:
        artifacts = {
            producers[step["with"]["name"]]
            for step in jobs[node]["steps"]
            if step.get("uses", "").startswith("actions/download-artifact@")
        }
        assert set(jobs[node]["needs"]) == (artifacts or {"workflow-graph"}), node
    assert set(jobs["python-coverage"]["needs"]) == {
        "python-pytest-unit",
        "python-pytest-integration",
    }
    assert set(jobs["web-coverage"]["needs"]) == {"web-vitest-unit", "web-vitest-components"}
    assert set(jobs["accept"]["needs"]) == (checks - {"visual-regression"}) | {"coverage-full"}
    assert jobs["image"]["needs"] == ["accept"]
    coverage = jobs["coverage-full"]["steps"]
    assert set(jobs["coverage-full"]["needs"]) == {"python-coverage", "web-coverage"}
    assert {"run": "make coverage-baseline"} in coverage
    assert any(
        step.get("uses", "").startswith("actions/cache/save@")
        and step["with"]["key"] == "coverage-baseline-v1-${{ github.sha }}"
        for step in coverage
    )


def test_release_consumes_images_from_successful_main_run() -> None:
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert main["name"] == "Quality Graph (push)"
    assert release["on"]["workflow_run"] == {
        "workflows": [main["name"]],
        "branches": ["main"],
        "types": ["completed"],
    }
    jobs = release["jobs"]
    publish = jobs["publish"]
    assert publish["if"] == (
        "github.event_name == 'workflow_run' && "
        "github.event.workflow_run.conclusion == 'success' && "
        "github.event.workflow_run.event == 'push' && "
        "github.event.workflow_run.head_repository.full_name == github.repository"
    )
    [checkout] = [
        step for step in publish["steps"] if step.get("uses", "").startswith("actions/checkout@")
    ]
    [download] = [
        step
        for step in publish["steps"]
        if step.get("uses", "").startswith("actions/download-artifact@")
    ]
    assert any(
        step.get("uses", "").startswith("actions/upload-artifact@")
        and step["with"]["name"] == "images-${{ github.sha }}"
        for step in main["jobs"]["image"]["steps"]
    )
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


def test_baseline_reuses_checked_reports_without_rebuilding_the_project() -> None:
    jobs = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())["jobs"]
    steps = jobs["coverage-full"]["steps"]
    downloads = {
        step["with"]["name"]: Path(step["with"]["path"])
        for step in steps
        if step.get("uses", "").startswith("actions/download-artifact@")
    }
    assert set(downloads) == {"python-coverage-summary", "web-coverage-summary"}
    for stack, target, report in (
        ("python", "backend", "server/coverage.json"),
        ("web", "frontend", "web/coverage/coverage-summary.json"),
    ):
        gate = jobs[f"{stack}-coverage"]["steps"]
        name = f"{stack}-coverage-summary"
        [upload] = [step for step in gate if step.get("with", {}).get("name") == name]
        assert upload["uses"].startswith("actions/upload-artifact@")
        assert upload["with"]["if-no-files-found"] == "error"
        assert upload["with"]["path"] == report
        assert downloads[name] / Path(report).name == Path(report)
        assert any(
            f"coverage-{target}-diff" in step.get("run", "") for step in gate[: gate.index(upload)]
        )
    commands = [step["run"] for step in steps if "run" in step]
    assert not any("-merge" in cmd or "setup-quality-graph" in cmd for cmd in commands)
    assert not any("setup-node" in step.get("uses", "") for step in steps)


def test_mutation_sandbox_delivers_quality_graph() -> None:
    """
    Assert the mutation sandbox delivers qg.yaml to the mutmut cwd.

    The release test parses qg.yaml relative to the pytest cwd, which is
    the mutants/ directory when mutmut runs the suite (m-back stats ran
    there), so the staged sandbox and mutmut's also_copy must deliver the
    file to that real cwd. Checking availability in the actual cwd covers
    the staged copy and the also_copy entry without pinning script text.
    """
    assert Path("qg.yaml").is_file()


def test_socrat_runner_routing() -> None:
    push = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())["jobs"]
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())["jobs"]
    route = "vars.SOCRAT_PAUSED != 'true' && 'monori-main' || 'ubuntu-latest'"
    guard = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    portable = "${{ " + guard + " && " + route + " }}"
    hosted = {
        "image": "ubuntu-latest",
        "frontend-budgets": "ubuntu-24.04",
        "test-slow": "ubuntu-latest",
        "frontend-performance": "ubuntu-latest",
        "visual-regression": "ubuntu-24.04-arm",
    }
    assert hosted.keys() <= push.keys()
    for key, job in push.items():
        assert job["runs-on"] == hosted.get(key, portable), key
    for job in review.values():
        if "monori-main" in job["runs-on"]:
            assert job["runs-on"] == portable
    for job in release.values():
        assert job["runs-on"] == "${{ " + route + " }}"
        assert job["environment"] == "socrat-main"


def test_push_check_publishes_outside_the_production_queue() -> None:
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    publisher = yaml.safe_load((ROOT / "quality-graph-push-check.yml").read_text())
    release = yaml.safe_load((ROOT / "github-release.yml").read_text())
    assert publisher["on"]["workflow_run"] == {
        "workflows": [main["name"]],
        "types": ["requested", "in_progress", "completed"],
    }
    assert publisher["on"]["schedule"]
    assert publisher["name"] not in release["on"]["workflow_run"]["workflows"]
    assert "concurrency" not in publisher
    job = publisher["jobs"]["publish"]
    assert job["concurrency"]["group"] != main["concurrency"]["group"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {"actions": "read", "checks": "write"}
