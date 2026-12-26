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
        "uv run --locked --group quality-graph --group ci python -m "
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


def test_selective_routes_preserve_cross_domain_checks() -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    nodes = graph["flows"]["review"]["nodes"]

    def selected(path: str) -> set[str]:
        active: set[str] = set()
        for name, node in nodes.items():
            if node.get("type") == "decision":
                if any(
                    Path(path).match(pattern)
                    or (pattern.endswith("/**") and path.startswith(pattern[:-2]))
                    or (pattern.startswith("**/") and Path(path).match(pattern[3:]))
                    for pattern in node["condition"]["changed"]
                ):
                    active.add(f"{name}.true")
            else:
                join = any if node.get("join") == "active" else all
                if join(edge in active for edge in node.get("needs", [])):
                    active.add(name)
        return active.intersection(nodes)

    docs = selected("README.md")
    assert {"docs-links", "lint-md", "spell", "prettier"} <= docs
    assert "bundle-size" in selected("docs/design.md")
    assert not docs.intersection({"rust-clippy", "python-pytest-unit", "build", "test-slow"})
    assert {"python-ruff", "python-pytest-integration", "python-mutation"} <= selected(
        "server/app/api.py"
    )
    assert "web-eslint" not in selected("server/app/api.py")
    assert {"web-eslint", "web-typescript", "web-mutation", "bundle-size"} <= selected(
        "web/src/page.tsx"
    )
    assert {"mfk-parity", "rust-clippy", "python-pytest-unit", "web-vitest-unit"} <= selected(
        "mfk/src/lib.rs"
    )
    assert {"postgres-finance", "lint-sql-postgres"} <= selected("server/postgres/data.sql")
    for path in ("Makefile", "qg.yaml", "scripts/setup-mfk.sh", "pyproject.toml"):
        assert selected(path) == set(nodes).intersection(graph["operations"])


def test_artifact_consumers_wait_for_their_producers() -> None:
    for workflow in ("quality-graph", "quality-graph-push"):
        jobs = yaml.safe_load(Path(f".github/workflows/{workflow}.yml").read_text())["jobs"]
        producers = {
            step["with"]["name"]: name
            for name, job in jobs.items()
            for step in job["steps"]
            if step.get("uses", "").startswith("actions/upload-artifact@")
        }
        for name, job in jobs.items():
            for step in job["steps"]:
                if step.get("uses", "").startswith("actions/download-artifact@"):
                    assert producers[step["with"]["name"]] in job["needs"], name
            assert job.get("permissions", {}).get("packages") != "write"
        assert producers["mfk-wasm"] == "wasm-build"
        assert producers["web-vitest-unit"] == "web-vitest-unit"
        assert producers["python-pytest-integration"] == "python-pytest-integration"


def test_compute_probe_is_a_separate_protected_push() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/socrat-compute.yml").read_text())
    graph = yaml.safe_load(Path("ci/compute/qg.yaml").read_text())
    assert workflow["on"] == {
        "push": {
            "branches": ["main"],
            "paths": ["ci/compute/**", ".github/workflows/socrat-compute.yml"],
        }
    }
    assert workflow["concurrency"]["cancel-in-progress"] is False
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
