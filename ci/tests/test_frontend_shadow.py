# Copyright (c) 2026
"""
Keep the frontend shadow workload separate from releases and PR credentials.
"""

from pathlib import Path

import yaml


def test_frontend_shadow_protected_routing() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/frontend-shadow.yml").read_text())
    assert set(workflow["on"]) == {"push"}
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert "web/**" in workflow["on"]["push"]["paths"]
    assert set(workflow["jobs"]) == {"frontend-hosted", "frontend-compute"}
    hosted = workflow["jobs"]["frontend-hosted"]
    remote = workflow["jobs"]["frontend-compute"]
    assert hosted["if"] == "github.ref_protected && vars.SOCRAT_FRONTEND_SHA != github.sha"
    assert remote["if"] == "github.ref_protected && vars.SOCRAT_FRONTEND_SHA == github.sha"
    assert "environment" not in hosted
    assert "secrets." not in str(hosted)
    assert hosted["steps"][0]["with"]["persist-credentials"] == "false"
    assert remote["environment"] == "socrat-frontend"
    assert "actions/checkout" not in str(remote)
    assert str(workflow).count("secrets.") == 1
    assert remote["steps"][0]["with"] == {
        "template": "frontend-shadow",
        "token": "${{ secrets.SOCRAT_COMPUTE_TOKEN }}",
        "revision": "${{ github.sha }}",
        "timeout": "1800",
    }
    for job in (hosted, remote):
        assert job["permissions"] == {"contents": "read"}
        assert job["runs-on"] == "ubuntu-24.04"
        assert job["steps"][-3]["with"]["adapter"] == "native"
        assert job["steps"][-3]["if"] == "always()"
        assert job["steps"][-1]["if"] == "always()"
        for step in job["steps"]:
            if "uses" in step:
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


def test_frontend_shadow_preflights_browsers_before_building() -> None:
    script = Path("scripts/frontend-shadow.sh").read_text()
    assert script.index("node check-browser.mjs") < script.index("up --build")
    root = Path("tools/frontend-perf")
    for module in ("browser", "check-browser", "socrat", "navigation", "prepare"):
        source = (root / f"{module}.mjs").read_text()
        assert "--no-sandbox" not in source
        if module in {"prepare", "navigation"}:
            assert "await launchBrowser()" in source
