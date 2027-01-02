# Copyright (c) 2026
"""
Keep budget measurements advisory and isolate Compute credentials.
"""

from pathlib import Path

import yaml


def test_frontend_budgets_are_main_only_and_advisory() -> None:
    graph = yaml.safe_load(Path("qg.yaml").read_text())
    assert graph["operations"]["frontend-budgets"]["policy"]["blocking"] is False
    jobs = yaml.safe_load(Path(".github/workflows/github-release.yml").read_text())["jobs"]
    hosted = jobs["frontend-budgets"]
    assert set(hosted["needs"]) == {"workflow-graph", "qg-admit"}
    assert "frontend-budgets" not in jobs["accept"]["needs"]
    assert "frontend-performance" in jobs["accept"]["needs"]
    assert "secrets." not in str(hosted)
    assert "scripts/frontend-shadow.sh" in str(hosted)


def test_frontend_shadow_uses_fresh_loopback_stack() -> None:
    script = Path("scripts/frontend-shadow.sh").read_text()
    compose = yaml.safe_load(Path("deploy/docker-compose.test.yml").read_text())
    assert compose["services"]["front"]["ports"] == ["${E2E_PORT:-8078}:8000"]
    assert "export E2E_PORT=127.0.0.1:8078" in script
    assert "export PERF_BASE_URL=http://127.0.0.1:8078" in script
    assert "$PERF_BASE_URL/openapi.json" in script
    assert "down --volumes" in script
    assert "git checkout" not in script
