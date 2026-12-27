# Copyright (c) 2026
"""Define measured values, comparison entries and performance configuration."""

from dataclasses import dataclass

from monori.common import JsonValue, array_value, object_value

type MeasurementKey = tuple[str, str]

TIERS = {"none": 0, "info": 1, "significant": 2, "critical": 3, "error": 4}


@dataclass(frozen=True)
class Measurement:
    """One measured run for a specific metric and route."""

    route_id: str
    route_label: str
    metric_id: str
    metric_label: str
    unit: str
    value: float


@dataclass(frozen=True)
class Entry:
    """Single metric comparison row used in performance summary output."""

    route_id: str
    route_label: str
    metric_id: str
    metric_label: str
    unit: str
    base: float
    current: float
    delta: float
    delta_percent: float | None
    tier: str
    reason: str


@dataclass(frozen=True)
class PerformanceOutputContext:
    """Metadata and configuration used to render performance outputs."""

    pr_number: int
    head_sha: str
    config: dict[str, JsonValue]


def config_parts(
    config: dict[str, JsonValue],
) -> tuple[int, list[dict[str, JsonValue]], dict[str, dict[str, JsonValue]]]:
    """Validate and return run count, Lighthouse routes, and metric definitions."""
    raw_runs = config.get("runs")
    if isinstance(raw_runs, bool) or not isinstance(raw_runs, int) or raw_runs < 1:
        message = "config.runs must be a positive integer"
        raise RuntimeError(message)
    routes = [
        object_value(route, "lighthouse route")
        for route in array_value(config.get("lighthouseRoutes"), "lighthouseRoutes")
    ]
    raw_metrics = object_value(config.get("metrics"), "metrics")
    metrics = {
        metric_id: object_value(metric, f"metric {metric_id}")
        for metric_id, metric in raw_metrics.items()
    }
    return raw_runs, routes, metrics
