# Copyright (c) 2026
import json
import os
from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(
    os.environ.get("MONORI_REPOSITORY_ROOT", Path(__file__).resolve().parents[2])
)

PRODUCTION_COMPOSE = REPOSITORY_ROOT / "deploy/docker-compose.yml"
DOCKER_DAEMON_CONFIG = REPOSITORY_ROOT / "deploy/docker-daemon.json"
DOCKER_GC_SERVICE = REPOSITORY_ROOT / "deploy/systemd/docker-disk-gc.service"
DOCKER_GC_TIMER = REPOSITORY_ROOT / "deploy/systemd/docker-disk-gc.timer"


def test_production_host_bounds_docker_storage() -> None:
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
