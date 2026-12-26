# Copyright (c) 2026
"""
Keep budget measurements advisory and isolate Compute credentials.
"""

from pathlib import Path

import yaml


def test_frontend_shadow_protected_routing() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/frontend-shadow.yml").read_text())
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert set(workflow["jobs"]) == {"frontend-compute"}
    remote = workflow["jobs"]["frontend-compute"]
    assert remote["if"] == (
        "github.ref == 'refs/heads/main' && github.ref_protected "
        "&& vars.SOCRAT_FRONTEND_SHA == github.sha"
    )
    assert remote["environment"] == "socrat-frontend"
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
