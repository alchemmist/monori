# Copyright (c) 2026
from pathlib import Path

import yaml


def test_python_gates_run_inside_the_locked_uv_environment() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/quality-graph.yml").read_text())

    for node_id in ("triple-quotes", "suppressions", "object-annotations", "time-bombs"):
        command = next(
            step["run"]
            for step in workflow["jobs"][node_id]["steps"]
            if step.get("id") == "quality-command"
        )
        assert command.startswith("uv run --locked --group quality-graph qg-python-")

    color_command = next(
        step["run"]
        for step in workflow["jobs"]["hardcoded-colors"]["steps"]
        if step.get("id") == "quality-command"
    )
    assert color_command.startswith(
        "uv run --locked --group quality-graph python -m "
        "monori.ci.quality_graph.checks.hardcoded_colors"
    )
    collect = next(
        step
        for step in workflow["jobs"]["hardcoded-colors"]["steps"]
        if step.get("id") == "quality-result"
    )
    assert collect["with"]["adapter"] == "native"
    assert collect["with"]["report-path"] == "reports/hardcoded-colors.json"


def test_mutation_and_performance_inputs_are_available() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/quality-graph.yml").read_text())

    setup = workflow["jobs"]["frontend-performance"]["steps"]
    assert {
        "run": "npx playwright install --with-deps chromium",
        "working-directory": "tools/frontend-perf",
    } in setup
    makefile = Path("Makefile").read_text()
    assert "common '*.py'" not in makefile


def test_compute_probe_is_a_separate_protected_push() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/socrat-compute.yml").read_text())
    graph = yaml.safe_load(Path("ci/compute/qg.yaml").read_text())
    assert workflow["on"] == {"push": {"branches": ["main"]}}
    assert set(workflow["jobs"]) == {"compute-probe"}
    job = workflow["jobs"]["compute-probe"]
    assert job["environment"] == "socrat-compute"
    assert job["permissions"] == {"contents": "read"}
    assert job["runs-on"] == "ubuntu-latest"
    command, collect, upload, enforce = job["steps"]
    probe = graph["operations"]["compute-probe"]
    assert (
        command["uses"]
        == probe["uses"]
        == ("alchemmist/socrat-compute@184dd290ec48dc020a51ab2b7a10a5e5e01e5310")
    )
    assert (
        command["with"]
        == probe["with"]
        == {
            "token": "${{ secrets.SOCRAT_COMPUTE_TOKEN }}",
            "template": "mutation",
            "revision": "7b0a95949711c14afd8353eaa9f769d6f34408ad",
            "timeout": "180",
        }
    )
    assert str(workflow).count("secrets.") == 1
    assert collect["with"]["adapter"] == "native"
    assert collect["with"]["report-path"] == "reports/compute.json"
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert enforce["if"] == "always()"
