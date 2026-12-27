# Copyright (c) 2026
"""Present frontend performance comparisons as review tables and summaries."""

from monori.ci.quality_graph.checks.performance_metrics import TIERS, Entry, config_parts
from monori.common import JsonValue, number_value, string_value

TIER_LABELS = {
    "none": "No regressions",
    "info": "Info",
    "significant": "Significant",
    "critical": "Critical",
    "error": "Measurement failure",
}
MS_PER_SECOND = 1000
TIER_EMOJI = {
    "none": "✅",
    "info": "💬",
    "significant": "⚠️",
    "critical": "❌",
    "error": "❌",
}
COMMENT_MARKER = "<!-- monori-frontend-performance -->"


def worst_tier(entries: list[Entry]) -> str:
    """Return the most severe tier present in a collection of report entries."""
    return max((entry.tier for entry in entries), key=lambda tier: TIERS[tier], default="none")


def format_value(value: float, unit: str) -> str:
    """Format a score or millisecond measurement for the Markdown report."""
    if unit == "score":
        return f"{value:.3f}"
    if abs(value) >= MS_PER_SECOND:
        return f"{value / MS_PER_SECOND:.2f} s"
    return f"{value:.0f} ms"


def format_delta(entry: Entry) -> str:
    """Format an entry's absolute and relative changes as report text."""
    sign = "+" if entry.delta > 0 else ""
    value = format_value(entry.delta, entry.unit)
    percent = "new" if entry.delta_percent is None else f"{entry.delta_percent:+.1f}%"
    return f"{sign}{value} ({percent})"


def format_delta_cell(entry: Entry) -> str:
    """Render a delta with the report color associated with its direction."""
    delta = format_delta(entry)
    if entry.delta > 0:
        return f'<font color="#c05640">{delta}</font>'
    if entry.delta < 0:
        return f'<font color="#2f855a">{delta}</font>'
    return delta


def tier_cell(tier: str) -> str:
    """Render a performance tier with its status symbol and human-readable label."""
    symbols = {"none": "✔", "info": "💬", "significant": "⚠", "critical": "✗"}
    return f"{symbols[tier]} {TIER_LABELS[tier]}"


def sorted_regressions(entries: list[Entry]) -> list[Entry]:
    """Return regressed entries ordered from the most to least severe."""
    return sorted(
        (entry for entry in entries if entry.tier != "none"),
        key=lambda entry: (
            TIERS[entry.tier],
            entry.delta_percent if entry.delta_percent is not None else float("inf"),
            entry.delta,
        ),
        reverse=True,
    )


def report_table(
    entries: list[Entry], *, include_route: bool = True, navigation: bool = False
) -> list[str]:
    """Render report entries as a navigation, routed, or metric-only Markdown table."""
    if navigation:
        lines = [
            "| Navigation | main | PR | Δ | Tier |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
    elif include_route:
        lines = [
            "| Route / interaction | Metric | main | PR | Δ | Tier |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ]
    else:
        lines = [
            "| Metric | main | PR | Δ | Tier |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
    for entry in entries:
        if navigation:
            first_column = entry.route_label
        elif include_route:
            first_column = f"{entry.route_label} | {entry.metric_label}"
        else:
            first_column = entry.metric_label
        lines.append(
            f"| {first_column} | {format_value(entry.base, entry.unit)} | "
            f"{format_value(entry.current, entry.unit)} | {format_delta_cell(entry)} | "
            f"{tier_cell(entry.tier)} |"
        )
    return lines


def report_sections(entries: list[Entry]) -> list[str]:
    """Group navigation and page measurements into Markdown report sections."""
    lines: list[str] = []
    navigation = [entry for entry in entries if entry.metric_id == "navigation"]
    pages: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.metric_id != "navigation":
            pages.setdefault(entry.route_id, []).append(entry)

    if navigation:
        lines.extend(
            ["### Navigation scenarios", "", *report_table(navigation, navigation=True), ""]
        )
    for page_entries in pages.values():
        lines.extend(
            [
                f"### {page_entries[0].route_label}",
                "",
                *report_table(page_entries, include_route=False),
                "",
            ]
        )
    return lines


def render_standards(config: dict[str, JsonValue]) -> list[str]:
    """Render standards."""
    _, _, metrics = config_parts(config)
    lines = [
        "<details>",
        "<summary>Blocking standards</summary>",
        "",
        (
            "The CI fails only for a Critical verdict or a measurement failure. "
            "None, Info, and Significant verdicts remain green."
        ),
        "",
    ]
    for metric_id, metric in metrics.items():
        label = string_value(metric.get("label"), f"{metric_id} label")
        unit = string_value(metric.get("unit"), "unit")
        noise = format_value(
            number_value(metric.get("noiseAbsolute"), "noiseAbsolute"),
            unit,
        )
        if metric.get("policy") == "ttfb":
            critical_percent = number_value(metric.get("criticalPercent"), "criticalPercent")
            critical_absolute = format_value(
                number_value(metric.get("criticalAbsolute"), "criticalAbsolute"),
                unit,
            )
            poor = format_value(number_value(metric.get("poor"), "poor"), unit)
            lines.append(
                f"- **{label}:** more than {critical_percent:.0f}% slower and at least "
                f"+{critical_absolute}, or enters the poor band (≥ {poor}) with at least +{noise}."
            )
            continue

        critical_percent = number_value(metric.get("criticalPercent"), "criticalPercent")
        line = f"- **{label}:** more than {critical_percent:.0f}% slower and at least +{noise}"
        if metric.get("poor") is not None:
            poor = format_value(number_value(metric.get("poor"), "poor"), unit)
            line += f", or crosses into the poor band (≥ {poor}) after clearing +{noise}"
        lines.append(line + ".")

    lines.extend(
        [
            (
                "- **Measurement failure:** the collector or comparator exits with status 2 "
                "and the CI fails; this is reported separately from a product regression."
            ),
            "",
            "</details>",
        ]
    )
    return lines


def render_report(
    entries: list[Entry],
    verdict: str,
    *,
    comment: bool,
    config: dict[str, JsonValue] | None = None,
) -> str:
    """Render report."""
    emoji = TIER_EMOJI[verdict]
    if comment:
        lines = [COMMENT_MARKER, "", f"## {emoji} Frontend performance", ""]
    else:
        lines = [f"## {emoji} Frontend performance", ""]

    if verdict == "critical":
        lines.extend(
            [
                "> [!CAUTION]",
                (
                    "> A critical runtime performance regression was detected. Fix the highlighted "
                    "route or metric before merging."
                ),
                "",
            ]
        )
    elif verdict == "significant":
        lines.extend(
            [
                "> [!WARNING]",
                (
                    "> Runtime performance regressed noticeably. The check still passes, but the "
                    "change should be reviewed."
                ),
                "",
            ]
        )
    elif verdict == "info":
        lines.extend(
            [
                "A small regression exceeded the configured noise floor. The check still passes.",
                "",
            ]
        )
    else:
        lines.extend(["No meaningful runtime performance regression was detected.", ""])

    regressions = sorted_regressions(entries)
    if regressions:
        lines.extend(["**Biggest regressions:**", ""])
        for entry in regressions[:5]:
            lines.append(
                f"- {entry.route_label} · {entry.metric_label}: "
                f"{format_value(entry.base, entry.unit)} → "
                f"{format_value(entry.current, entry.unit)} · {format_delta(entry)} — "
                f"{entry.reason}"
            )
        lines.append("")

    if comment:
        lines.extend(["<details>", "<summary>Full performance report</summary>", ""])
    lines.extend(report_table(entries) if comment else report_sections(entries))
    if comment:
        lines.extend(["", "</details>"])
    elif config is not None:
        lines.extend(["", *render_standards(config)])
    return "\n".join(lines).rstrip() + "\n"
