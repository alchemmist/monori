# Copyright (c) 2026
import json
import os
import re
from pathlib import Path
from typing import ClassVar, TypedDict, cast

import yaml

WorkflowStep = TypedDict("WorkflowStep", {"uses": str, "with": dict[str, str]}, total=False)


WorkflowJob = TypedDict(
    "WorkflowJob",
    {
        "if": str,
        "needs": str | list[str],
        "permissions": dict[str, str],
        "steps": list[WorkflowStep],
    },
    total=False,
)


class WorkflowDocument(TypedDict):
    jobs: dict[str, WorkflowJob]


REPOSITORY_ROOT = Path(
    os.environ.get("MONORI_REPOSITORY_ROOT", Path(__file__).resolve().parents[2])
)

WORKFLOW = REPOSITORY_ROOT / ".github/workflows/mutation-full.yaml"
PRODUCTION_COMPOSE = REPOSITORY_ROOT / "deploy/docker-compose.yml"
DOCKER_DAEMON_CONFIG = REPOSITORY_ROOT / "deploy/docker-daemon.json"
DOCKER_GC_SERVICE = REPOSITORY_ROOT / "deploy/systemd/docker-disk-gc.service"
DOCKER_GC_TIMER = REPOSITORY_ROOT / "deploy/systemd/docker-disk-gc.timer"


class TestMainWorkflowGraph:
    source: ClassVar[str]
    workflow: ClassVar[WorkflowDocument]

    @classmethod
    def setup_class(cls) -> None:
        cls.source = WORKFLOW.read_text()
        cls.workflow = cast("WorkflowDocument", yaml.safe_load(cls.source))

    def test_mutation_sweep_is_not_triggered_by_push(self) -> None:
        triggers = yaml.safe_load(self.source)["on"]
        assert set(triggers) == {"schedule", "workflow_dispatch"}

    def test_full_mutation_sweep_runs_in_parallel_with_reusable_caches(self) -> None:
        jobs = self.workflow["jobs"]

        for job in ("mutation-full-frontend", "mutation-full-backend"):
            assert "needs" not in jobs[job]

        frontend = re.search(
            r"^    mutation-full-frontend:\n(?P<body>.*?)(?=^    \S|\Z)",
            self.source,
            re.MULTILINE | re.DOTALL,
        )
        backend = re.search(
            r"^    mutation-full-backend:\n(?P<body>.*?)(?=^    \S|\Z)",
            self.source,
            re.MULTILINE | re.DOTALL,
        )
        assert frontend is not None
        assert backend is not None
        assert "sha256sum web/package-lock.json" in frontend.group("body")
        assert "path: web/reports/stryker-incremental.json" in frontend.group("body")
        assert "restore-keys:" in frontend.group("body")
        assert "steps.web-deps.outputs.hash" in frontend.group("body")
        assert "hashFiles('web/stryker.conf.ts')" in frontend.group("body")
        assert "${{ github.sha }}" in frontend.group("body")
        assert "hashFiles('web/package.json')" not in frontend.group("body")
        assert "uses: actions/cache/restore@v6" in frontend.group("body")
        assert "id: restore-stryker" in frontend.group("body")
        assert "uses: actions/cache/save@v6" in frontend.group("body")
        restore, _, save = frontend.group("body").partition("uses: actions/cache/save@v6")
        assert "steps.web-deps.outputs.hash" in restore
        assert "steps.web-deps.outputs.hash" in save
        assert "steps.restore-stryker.outputs.cache-hit != 'true'" in frontend.group("body")
        assert "run: make m-front" in frontend.group("body")
        assert "path: mutants" in backend.group("body")
        assert "sha256sum uv.lock" in backend.group("body")
        assert "restore-keys:" in backend.group("body")
        assert "-main-" in backend.group("body")
        assert "steps.py-deps.outputs.hash" in backend.group("body")
        assert "hashFiles('pyproject.toml')" not in backend.group("body")
        assert "${{ github.sha }}" in backend.group("body")
        assert "uses: actions/cache/restore@v6" in backend.group("body")
        assert "id: restore-mutmut" in backend.group("body")
        assert "uses: actions/cache/save@v6" in backend.group("body")
        restore, _, save = backend.group("body").partition("uses: actions/cache/save@v6")
        assert "steps.py-deps.outputs.hash" in restore
        assert "steps.py-deps.outputs.hash" in save
        assert "steps.restore-mutmut.outputs.cache-hit != 'true'" in backend.group("body")
        assert "run: make m-back" in backend.group("body")

        report_needs = jobs["mutation-full-report"].get("needs")
        assert isinstance(report_needs, list)
        assert set(report_needs) == {
            "mutation-full-frontend",
            "mutation-full-backend",
        }
        report = self.workflow["jobs"]["mutation-full-report"]
        assert report["if"] == (
            "always() && github.event_name == 'schedule' && "
            "(needs.mutation-full-frontend.result == 'failure' || "
            "needs.mutation-full-backend.result == 'failure')"
        )
        assert report["permissions"] == {"issues": "write"}
        report_source = re.search(
            r"^    mutation-full-report:\n(?P<body>.*?)(?=^    \S|\Z)",
            self.source,
            re.MULTILINE | re.DOTALL,
        )
        assert report_source is not None
        assert "uses: actions/github-script@v9" in report_source.group("body")
        assert "FRONTEND_RESULT:" in report_source.group("body")
        assert "BACKEND_RESULT:" in report_source.group("body")
        assert "github.paginate" in report_source.group("body")
        assert "!issue.pull_request" in report_source.group("body")

    def test_production_host_bounds_docker_storage(self) -> None:
        compose = yaml.safe_load(PRODUCTION_COMPOSE.read_text())
        expected_logging = {
            "driver": "local",
            "options": {"max-size": "20m", "max-file": "3"},
        }
        for service in ("monori", "back", "sync"):
            assert compose["services"][service]["logging"] == expected_logging

        assert compose["services"]["monori"]["depends_on"] == {
            "back": {"condition": "service_healthy"}
        }
        assert compose["services"]["back"]["depends_on"] == {
            "sync": {"condition": "service_healthy"}
        }
        assert "openapi.json" in compose["services"]["back"]["healthcheck"]["test"][-1]
        assert "/health" in compose["services"]["sync"]["healthcheck"]["test"][-1]

        assert json.loads(DOCKER_DAEMON_CONFIG.read_text()) == {
            "log-driver": "local",
            "log-opts": {"max-size": "20m", "max-file": "3"},
        }
        gc_service = DOCKER_GC_SERVICE.read_text()
        assert "--max-used-space 4gb --min-free-space 8gb" in gc_service
        assert "image prune -af --filter until=48h" in gc_service
        assert "container prune -f --filter until=48h" in gc_service
        assert "OnCalendar=*-*-* 03:30:00" in DOCKER_GC_TIMER.read_text()
