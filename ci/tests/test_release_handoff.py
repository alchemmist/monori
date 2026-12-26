# Copyright (c) 2026
from pathlib import Path

import yaml

ROOT = Path(".github/workflows")


def test_main_runs_review_graph_before_building_images() -> None:
    review = yaml.safe_load((ROOT / "quality-graph.yml").read_text())["jobs"]
    main = yaml.safe_load((ROOT / "quality-graph-push.yml").read_text())
    assert main["on"] == {"push": {"branches": ["main"]}}
    jobs = main["jobs"]
    assert "workflow-graph" in jobs
    assert not jobs["workflow-graph"].get("needs")
    assert "build" in review
    checks = {name for name, job in review.items() if "QG_OPERATION_ID" in job.get("env", {})}
    assert checks == set(yaml.safe_load(Path("qg.yaml").read_text())["dags"]["main-checks"]) - {
        "coverage-full"
    }
    assert set(jobs) == checks | {"coverage-full", "accept", "image"}
    assert {node for node, job in jobs.items() if not job.get("needs")} == {"workflow-graph"}
    declaration = yaml.safe_load(Path("qg.yaml").read_text())["flows"]["review"]["nodes"]
    parents: dict[str, set[str]] = {}
    for key, spec in declaration.items():
        parents[key] = set()
        for edge in spec.get("needs", []):
            parent, _, port = edge.partition(".")
            if port != "false":
                parents[key].update({parent} if parent in checks else parents[parent])
    for node in checks:
        check = review[node]
        expected = {"workflow-graph"} if node == "visual-regression" else parents[node]
        assert set(jobs[node].get("needs", [])) == expected
        assert jobs[node]["env"]["QG_OPERATION_ID"] == check["env"]["QG_OPERATION_ID"]
        if "BASE" in check["env"]:
            assert "github.event.before" in jobs[node]["env"]["BASE"]
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    advisory = {
        key for key in checks if graph["operations"][key].get("policy", {}).get("blocking") is False
    }
    assert advisory == {"visual-regression"}
    assert set(jobs["accept"]["needs"]) == (checks - advisory) | {"coverage-full"}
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
    assert push["workflow-graph"]["runs-on"] == portable
    for job in [*push.values(), *review.values()]:
        if "monori-main" in job["runs-on"]:
            assert job["runs-on"] == portable
    for key in ("image", "test-slow", "frontend-performance"):
        assert push[key]["runs-on"] == "ubuntu-latest"
    for job in release.values():
        assert job["runs-on"] == "${{ " + route + " }}"
        assert job["environment"] == "socrat-main"
