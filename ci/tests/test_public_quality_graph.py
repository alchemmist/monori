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
        return active.intersection(graph["operations"])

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
        assert selected(path) == set(graph["operations"])


def test_artifact_consumers_wait_for_their_producers() -> None:
    for workflow in ("quality-graph", "release"):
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
            if job.get("permissions", {}).get("packages") == "write":
                assert (workflow, name) == ("release", "publish")
        assert producers["mfk-wasm"] == "wasm-build"
        assert producers["web-vitest-unit"] == "web-vitest-unit"
        assert producers["python-pytest-integration"] == "python-pytest-integration"
