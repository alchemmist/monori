# Copyright (c) 2026
"""
Keep budget measurements advisory and isolate Compute credentials.
"""

from pathlib import Path

import yaml


def test_frontend_budgets_are_main_only_and_advisory() -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    assert graph["operations"]["frontend-budgets"]["policy"]["blocking"] is False
    jobs = yaml.safe_load(Path(".github/workflows/quality-graph-train.yml").read_text())["jobs"]
    hosted = jobs["frontend-budgets"]
    assert set(hosted["needs"]) == {"workflow-graph", "qg-admit"}
    assert "frontend-budgets" not in jobs["accept"]["needs"]
    assert "frontend-performance" in jobs["accept"]["needs"]
    assert "secrets." not in str(hosted)
    assert "scripts/frontend-shadow.sh" in str(hosted)


def test_frontend_shadow_protected_routing() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/frontend-shadow.yml").read_text())
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert set(workflow["jobs"]) == {"frontend-compute"}
    remote = workflow["jobs"]["frontend-compute"]
    assert remote["if"] == (
        "github.ref == 'refs/heads/main' && github.ref_protected "
        "&& vars.SOCRAT_FRONTEND_SHA == github.sha"
    )
    assert remote["environment"] == {"name": "socrat-frontend", "deployment": False}
    assert "actions/checkout" not in str(remote)
    assert str(workflow).count("secrets.") == 1
    assert remote["steps"][0]["with"] == {
        "template": "frontend-shadow",
        "token": "${{ secrets.SOCRAT_COMPUTE_TOKEN }}",
        "revision": "${{ github.sha }}",
        "timeout": "1800",
    }
    assert workflow["permissions"] == {"contents": "read"}
    for step in remote["steps"]:
        assert len(step["uses"].split("@")[1]) == 40


def test_frontend_shadow_uses_fresh_loopback_stack() -> None:
    script = Path("scripts/frontend-shadow.sh").read_text()
    compose = yaml.safe_load(Path("deploy/docker-compose.test.yml").read_text())
    assert compose["services"]["front"]["ports"] == ["${E2E_PORT:-8078}:8000"]
    assert "export E2E_PORT=127.0.0.1:8078" in script
    assert "export PERF_BASE_URL=http://127.0.0.1:8078" in script
    assert "$PERF_BASE_URL/openapi.json" in script
    assert "down --volumes" in script
    assert "git checkout" not in script
