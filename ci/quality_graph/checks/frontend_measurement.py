# Copyright (c) 2026
"""Compare frontend performance measurements and render the CI report."""

import argparse
import json
import logging
import re
import statistics
import urllib.parse
from dataclasses import asdict
from pathlib import Path

from monori.ci.quality_graph.checks.performance_metrics import (
    Entry,
    Measurement,
    MeasurementKey,
    PerformanceOutputContext,
    config_parts,
)
from monori.ci.quality_graph.checks.performance_report import (
    COMMENT_MARKER,
    render_report,
    worst_tier,
)
from monori.common import JsonValue, array_value, number_value, object_value, string_value

SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


def decode_json(path: Path) -> JsonValue:
    """Decode json."""
    value: JsonValue = json.loads(path.read_text())
    return value


def median(values: list[float], expected_runs: int, context: str) -> float:
    """Return the median after verifying that every configured run produced a value."""
    if len(values) != expected_runs:
        message = f"{context} has {len(values)} runs; expected {expected_runs}"
        raise RuntimeError(message)
    return float(statistics.median(values))


def load_lighthouse(
    directory: Path, config: dict[str, JsonValue]
) -> dict[MeasurementKey, Measurement]:
    """Load lighthouse."""
    runs, routes, metrics = config_parts(config)
    route_by_path = {string_value(route.get("path"), "route path"): route for route in routes}
    values: dict[MeasurementKey, list[float]] = {}

    for report_path in sorted(directory.glob("*.json")):
        raw = decode_json(report_path)
        if not isinstance(raw, dict) or "audits" not in raw:
            continue
        report = object_value(raw, str(report_path))
        raw_url = report.get("finalUrl") or report.get("requestedUrl")
        route_path = urllib.parse.urlparse(string_value(raw_url, "Lighthouse URL")).path
        route = route_by_path.get(route_path)
        if route is None:
            message = f"Unexpected Lighthouse route {route_path}"
            raise RuntimeError(message)
        route_id = string_value(route.get("id"), "route id")
        warnings = array_value(report.get("runWarnings", []), "Lighthouse runWarnings")
        if warnings:
            details = "; ".join(string_value(item, "Lighthouse warning") for item in warnings)
            message = f"Lighthouse runWarnings for {route_path} ({report_path.name}): {details}"
            raise RuntimeError(message)
        audits = object_value(report.get("audits"), "Lighthouse audits")
        for metric_id in metrics:
            if metric_id == "navigation":
                continue
            audit = object_value(audits.get(metric_id), f"Lighthouse audit {metric_id}")
            value = number_value(audit.get("numericValue"), f"{metric_id}.numericValue")
            values.setdefault((route_id, metric_id), []).append(value)

    measurements: dict[MeasurementKey, Measurement] = {}
    for route in routes:
        route_id = string_value(route.get("id"), "route id")
        route_label = string_value(route.get("label"), "route label")
        for metric_id, metric in metrics.items():
            if metric_id == "navigation":
                continue
            metric_label = string_value(metric.get("label"), f"{metric_id} label")
            unit = string_value(metric.get("unit"), f"{metric_id} unit")
            key = (route_id, metric_id)
            measurements[key] = Measurement(
                route_id=route_id,
                route_label=route_label,
                metric_id=metric_id,
                metric_label=metric_label,
                unit=unit,
                value=median(values.get(key, []), runs, f"{route_label} {metric_label}"),
            )
    return measurements


def load_navigation(path: Path, config: dict[str, JsonValue]) -> dict[MeasurementKey, Measurement]:
    """Load navigation."""
    runs, _, metrics = config_parts(config)
    navigation_metric = metrics["navigation"]
    root = object_value(decode_json(path), str(path))
    scenarios = array_value(root.get("scenarios"), "navigation scenarios")
    measurements: dict[MeasurementKey, Measurement] = {}
    for raw_scenario in scenarios:
        scenario = object_value(raw_scenario, "navigation scenario")
        scenario_id = string_value(scenario.get("id"), "navigation scenario id")
        label = string_value(scenario.get("label"), "navigation scenario label")
        values = [
            number_value(value, f"{label} duration")
            for value in array_value(scenario.get("valuesMs"), f"{label} values")
        ]
        key = (scenario_id, "navigation")
        if key in measurements:
            message = f"Duplicate navigation scenario {scenario_id}"
            raise RuntimeError(message)
        measurements[key] = Measurement(
            route_id=scenario_id,
            route_label=label,
            metric_id="navigation",
            metric_label=string_value(navigation_metric.get("label"), "navigation label"),
            unit=string_value(navigation_metric.get("unit"), "navigation unit"),
            value=median(values, runs, label),
        )

    configured = {
        string_value(
            object_value(scenario, "configured navigation scenario").get("id"),
            "configured navigation id",
        )
        for scenario in array_value(config.get("navigationScenarios"), "navigationScenarios")
    }
    measured = {route_id for route_id, _ in measurements}
    if measured != configured:
        missing = ", ".join(sorted(configured - measured)) or "none"
        extra = ", ".join(sorted(measured - configured)) or "none"
        message = f"Navigation scenarios differ from config; missing={missing}; extra={extra}"
        raise RuntimeError(message)
    return measurements


def load_measurements(
    directory: Path, config: dict[str, JsonValue]
) -> dict[MeasurementKey, Measurement]:
    """Load measurements."""
    lighthouse = load_lighthouse(directory / "lighthouse", config)
    navigation = load_navigation(directory / "navigation.json", config)
    return lighthouse | navigation


def band(value: float, metric: dict[str, JsonValue]) -> str | None:
    """Return the configured performance band for a value, if bands are defined."""
    raw_good = metric.get("good")
    raw_poor = metric.get("poor")
    if raw_good is None or raw_poor is None:
        return None
    good = number_value(raw_good, "good band")
    poor = number_value(raw_poor, "poor band")
    if value <= good:
        return "good"
    if value >= poor:
        return "poor"
    return "needs improvement"


def threshold(metric: dict[str, JsonValue], name: str, default: float = 0) -> float:
    """Return a numeric metric threshold or its default when omitted."""
    raw = metric.get(name)
    return default if raw is None else number_value(raw, name)


def classify_band_crossing(
    base: float, current: float, delta: float, metric: dict[str, JsonValue]
) -> tuple[str, str] | None:
    """Classify a regression that crosses a configured performance band."""
    base_band = band(base, metric)
    current_band = band(current, metric)
    absolute_noise = threshold(metric, "noiseAbsolute")
    if current_band == "poor" and base_band != "poor" and delta >= absolute_noise:
        return "critical", "crossed into the poor band"
    if base_band == "good" and current_band == "needs improvement" and delta >= absolute_noise:
        return "significant", "crossed out of the good band"
    return None


def classify_ttfb(
    delta: float, delta_percent: float, metric: dict[str, JsonValue]
) -> tuple[str, str] | None:
    """Classify a TTFB regression using both relative and absolute thresholds."""
    if metric.get("policy") != "ttfb":
        return None
    critical_percent = threshold(metric, "criticalPercent")
    critical_absolute = threshold(metric, "criticalAbsolute")
    significant_percent = threshold(metric, "significantPercent")
    significant_absolute = threshold(metric, "significantAbsolute")
    if delta_percent > critical_percent and delta >= critical_absolute:
        return "critical", (
            f"TTFB grew by more than {critical_percent:.0f}% "
            f"and at least {critical_absolute:.0f} ms"
        )
    if delta_percent > significant_percent and delta >= significant_absolute:
        return "significant", (
            f"TTFB grew by more than {significant_percent:.0f}% "
            f"and at least {significant_absolute:.0f} ms"
        )
    return None


def classify_relative(
    delta: float, delta_percent: float, metric: dict[str, JsonValue]
) -> tuple[str, str]:
    """Classify a regression against noise and relative thresholds."""
    absolute_noise = threshold(metric, "noiseAbsolute")
    if delta_percent <= threshold(metric, "noisePercent") or delta < absolute_noise:
        return "none", "within the noise floor"
    if metric.get("policy") != "ttfb":
        critical_percent = threshold(metric, "criticalPercent")
        if delta_percent > critical_percent:
            return "critical", f"more than {critical_percent:.0f}% slower"
        significant_percent = threshold(metric, "significantPercent")
        if delta_percent > significant_percent:
            return "significant", f"more than {significant_percent:.0f}% slower"
    return "info", "above the noise floor"


def classify(base: float, current: float, metric: dict[str, JsonValue]) -> tuple[str, str]:
    """Classify a performance change using configured bands and thresholds."""
    delta = current - base
    if delta <= 0:
        return "none", "same or better"

    band_result = classify_band_crossing(base, current, delta, metric)
    if band_result is not None:
        return band_result

    delta_percent = float("inf") if base <= 0 else delta / base * 100
    ttfb_result = classify_ttfb(delta, delta_percent, metric)
    if ttfb_result is not None:
        return ttfb_result
    return classify_relative(delta, delta_percent, metric)


def compare_measurements(
    base: dict[MeasurementKey, Measurement],
    current: dict[MeasurementKey, Measurement],
    config: dict[str, JsonValue],
) -> list[Entry]:
    """Compare matching baseline and PR measurements and classify every delta."""
    if set(base) != set(current):
        missing = ", ".join(
            f"{route}/{metric}" for route, metric in sorted(set(base) - set(current))
        )
        extra = ", ".join(f"{route}/{metric}" for route, metric in sorted(set(current) - set(base)))
        message = (
            "PR measurements differ from main; "
            f"missing={missing or 'none'}; extra={extra or 'none'}"
        )
        raise RuntimeError(message)

    _, _, metrics = config_parts(config)
    entries: list[Entry] = []
    for key in sorted(base):
        before = base[key]
        after = current[key]
        metric = metrics[before.metric_id]
        tier, reason = classify(before.value, after.value, metric)
        delta = after.value - before.value
        delta_percent = None if before.value == 0 else delta / before.value * 100
        entries.append(
            Entry(
                route_id=before.route_id,
                route_label=before.route_label,
                metric_id=before.metric_id,
                metric_label=before.metric_label,
                unit=before.unit,
                base=before.value,
                current=after.value,
                delta=delta,
                delta_percent=delta_percent,
                tier=tier,
                reason=reason,
            )
        )
    return entries


def write_json(path: Path, value: JsonValue) -> None:
    """Write json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def write_outputs(
    output: Path,
    entries: list[Entry],
    verdict: str,
    context: PerformanceOutputContext,
) -> None:
    """Write outputs."""
    output.mkdir(parents=True, exist_ok=True)
    report: dict[str, JsonValue] = {
        "schemaVersion": SCHEMA_VERSION,
        "prNumber": context.pr_number,
        "headSha": context.head_sha,
        "verdict": verdict,
        "commentRequired": verdict != "none",
        "entries": [asdict(entry) for entry in entries],
    }
    write_json(output / "report.json", report)
    (output / "summary.md").write_text(
        render_report(entries, verdict, comment=False, config=context.config)
    )
    (output / "comment.md").write_text(
        "" if verdict == "none" else render_report(entries, verdict, comment=True)
    )


def write_error(output: Path, message: str, pr_number: int, head_sha: str) -> None:
    """Write error."""
    output.mkdir(parents=True, exist_ok=True)
    longest_backtick_run = max(
        (len(run) for run in re.findall(r"`+", message)),
        default=0,
    )
    fence = "`" * max(3, longest_backtick_run + 1)
    summary = (
        "## Frontend performance\n\n"
        "### ❌ Measurement failure\n\n"
        "The performance comparison could not finish. This is an infrastructure or "
        "measurement failure, not a detected product regression.\n\n"
        f"{fence}text\n{message}\n{fence}\n"
    )
    comment = (
        f"{COMMENT_MARKER}\n"
        "## ❌ Frontend performance — measurement failure\n\n"
        "> [!CAUTION]\n"
        "> The performance comparison could not finish. Check the workflow logs and rerun it; "
        "this does not mean that a product regression was measured.\n"
    )
    report: dict[str, JsonValue] = {
        "schemaVersion": SCHEMA_VERSION,
        "prNumber": pr_number,
        "headSha": head_sha,
        "verdict": "error",
        "commentRequired": True,
        "message": message,
        "entries": [],
    }
    write_json(output / "report.json", report)
    (output / "summary.md").write_text(summary)
    (output / "comment.md").write_text(comment)


def parse_args() -> argparse.Namespace:
    """Parse args."""
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    compare = subparsers.add_parser("compare")
    compare.add_argument("--base-dir", type=Path, required=True)
    compare.add_argument("--pr-dir", type=Path, required=True)
    compare.add_argument("--config", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--pr-number", type=int, default=0)
    compare.add_argument("--head-sha", default="")

    error = subparsers.add_parser("error")
    error.add_argument("--output", type=Path, required=True)
    error.add_argument("--message", required=True)
    error.add_argument("--pr-number", type=int, default=0)
    error.add_argument("--head-sha", default="")
    return parser.parse_args()


def main() -> int:
    """Run this module as a CLI entrypoint and return its exit code."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parse_args()
    if args.command == "error":
        write_error(args.output, args.message, args.pr_number, args.head_sha)
        return 0

    config = object_value(decode_json(args.config), "config")
    base = load_measurements(args.base_dir, config)
    current = load_measurements(args.pr_dir, config)
    entries = compare_measurements(base, current, config)
    verdict = worst_tier(entries)
    write_outputs(
        args.output,
        entries,
        verdict,
        PerformanceOutputContext(args.pr_number, args.head_sha, config),
    )
    return 1 if verdict == "critical" else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, LookupError, TypeError, RuntimeError) as error:
        logger.exception("frontend performance")
        raise SystemExit(2) from error
