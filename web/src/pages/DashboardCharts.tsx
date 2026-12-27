import { useMemo } from "react";
import {
    CompositeChart,
    DonutChart,
    type CompositeChartSeries,
    type DonutChartCell,
} from "@mantine/charts";
import { ChartBoundary, observeChartWidth } from "../components/ChartCard.jsx";
import { TrendChartTooltip } from "../components/ChartTooltip.jsx";
import TimeNavigator from "../components/TimeNavigator.jsx";
import { Button } from "@mantine/core";
import InlineSelect from "../ui/InlineSelect.jsx";
import { MONTHS_SHORT } from "../format.js";
import { SERIES, cartesian, chartMoney } from "./chartTheme.js";

export type TrendRange = [number, number];

type PresetId = "6m" | "1y" | "3y" | "5y" | "ytd" | "all";

interface Preset {
    id: PresetId;
    label: string;
}

const PRESET_MONTHS = { "6m": 6, "1y": 12, "3y": 36, "5y": 60 };

const PRESETS: Preset[] = [
    { id: "6m", label: "6m" },
    { id: "1y", label: "1y" },
    { id: "3y", label: "3y" },
    { id: "5y", label: "5y" },
    { id: "ytd", label: "YTD" },
    { id: "all", label: "All" },
];

// Income/expense bars + a savings-rate line on a secondary axis.
const TREND_SERIES: CompositeChartSeries[] = [
    { name: "Income", color: SERIES.income, type: "bar" },
    { name: "Expenses", color: SERIES.expense, type: "bar" },
    { name: "Savings rate %", color: SERIES.accent, type: "line", yAxisId: "right" },
];

// 'YYYY-MM' → "Jan '24" for the trend/cumulative x-axis ticks
export function fmtMonthTick(key: string) {
    if (!key) return "";
    return `${MONTHS_SHORT[+key.slice(5, 7) - 1]} '${key.slice(2, 4)}`;
}

export function CategoryDonut({
    fluid,
    data,
    active,
    setActive,
}: {
    fluid: boolean;
    data: DonutChartCell[];
    active: string | null;
    setActive: (value: string | null) => void;
}) {
    if (!data.length) return <div className="chart-card__empty">No categorized entries yet</div>;
    return (
        <>
            <ChartBoundary>
                <DonutChart
                    data={data}
                    size={196}
                    {...(fluid
                        ? {
                              className: "dash-grid-ring",
                              pieProps: { outerRadius: "100%", innerRadius: "63%" },
                          }
                        : {})}
                    thickness={36}
                    paddingAngle={0}
                    strokeWidth={0}
                    tooltipDataSource="segment"
                    valueFormatter={chartMoney}
                    cellProps={(cell) => ({
                        opacity: active != null && active !== "" && cell.name !== active ? 0.3 : 1,
                        style: { transition: "opacity 120ms" },
                    })}
                />
            </ChartBoundary>
            <ul className="donut-legend">
                {data.map((d) => (
                    <li
                        key={d.name}
                        data-dim={
                            active != null && active !== "" && d.name !== active ? "" : undefined
                        }
                        onMouseEnter={() => setActive(d.name)}
                        onMouseLeave={() => setActive(null)}
                    >
                        <span className="donut-legend__dot" style={{ background: d.color }} />
                        {d.name}
                    </li>
                ))}
            </ul>
        </>
    );
}

function fmtMonthKey(key: string | undefined) {
    if (key == null || key === "") return "";
    return `${MONTHS_SHORT[+key.slice(5, 7) - 1]} ${key.slice(0, 4)}`;
}

export function TrendChart({
    trendRange,
    setTrendRange,
    rates,
    closed,
    now,
}: {
    trendRange: TrendRange | null;
    setTrendRange: (range: TrendRange) => void;
    rates: Record<string, number | null>;
    closed: [string, { income: number; expense: number }][];
    now: Date;
}) {
    const items = useMemo(() => closed.map(([key, v]) => ({ key, value: v.expense })), [closed]);
    const presetRange = (id: PresetId): TrendRange => {
        const n = closed.length;
        if (n === 0) return [0, 0];
        if (id === "all") return [0, n - 1];
        if (id === "ytd") {
            const i = closed.findIndex(([k]) => k.startsWith(String(now.getFullYear())));
            return [i === -1 ? Math.max(0, n - 1) : i, n - 1];
        }
        const m = PRESET_MONTHS[id];
        return [Math.max(0, n - m), n - 1];
    };
    const [trendLo, trendHi] = trendRange ?? presetRange("3y");
    const activePreset = PRESETS.find((p) => {
        const [a, b] = presetRange(p.id);
        return a === trendLo && b === trendHi;
    })?.id;

    // Chart 1: income/expense bars + savings rate line over the selected window.
    // 1-2-1 weighted moving average on the rate so the line reads as a calm curve.
    const trendData = useMemo(() => {
        const rows = closed.slice(trendLo, trendHi + 1);
        const rate = (j: number): number | null => {
            const [key] = rows[Math.max(0, Math.min(rows.length - 1, j))]!;
            const value = rates[key];
            return value == null ? null : Math.max(-100, Math.min(100, value * 100));
        };
        return rows.map(([k, v], i) => {
            const [a, b, c] = [rate(i - 1), rate(i), rate(i + 1)];
            let sr = null;
            if (b != null) {
                const parts: Array<[number, number]> = [
                    [a, 1],
                    [b, 2],
                    [c, 1],
                ].filter((part): part is [number, number] => part[0] != null);
                const w = parts.reduce((s, [, ww]) => s + ww, 0);
                sr = Math.round(parts.reduce((s, [x, ww]) => s + x * ww, 0) / w);
            }
            return {
                x: k,
                Income: v.income / 100,
                Expenses: v.expense / 100,
                "Savings rate %": sr,
            };
        });
    }, [closed, trendLo, trendHi, rates]);

    return (
        <div className="card chart-card chart-card_wide">
            <div className="chart-card__head">
                <div className="chart-card__title">
                    Income vs expenses · {fmtMonthKey(closed[trendLo]?.[0])} —{" "}
                    {fmtMonthKey(closed[trendHi]?.[0])}
                    <span className="chart-card__hint">
                        {" "}
                        · {trendHi - trendLo + 1} months · drag to zoom
                    </span>
                </div>
                <div className="preset-row">
                    {PRESETS.map((p) => (
                        <Button
                            key={p.id}
                            size="s"
                            variant="subtle"
                            data-tone={activePreset === p.id ? undefined : "secondary"}
                            data-selected={activePreset === p.id || undefined}
                            onClick={() => setTrendRange(presetRange(p.id))}
                        >
                            {p.label}
                        </Button>
                    ))}
                </div>
            </div>
            <div ref={observeChartWidth} className="chart-card__body chart-card__body_tall">
                <ChartBoundary>
                    <CompositeChart
                        h="100%"
                        data={trendData}
                        dataKey="x"
                        series={TREND_SERIES}
                        withLegend
                        withDots={false}
                        connectNulls={false}
                        withRightYAxis
                        rightYAxisProps={{ tickFormatter: (v) => `${v}%` }}
                        xAxisProps={{ tickFormatter: fmtMonthTick, minTickGap: 24 }}
                        {...cartesian}
                        tooltipProps={{ content: TrendChartTooltip }}
                    />
                </ChartBoundary>
            </div>
            <TimeNavigator items={items} range={[trendLo, trendHi]} onChange={setTrendRange} />
        </div>
    );
}

type Period = { year: string; month: string };

export function periodLabel(period: Period, key: string) {
    if (period.year === "all") return fmtMonthTick(key);
    if (period.month !== "all") return String(Number(key.slice(8)));
    return MONTHS_SHORT[Number(key.slice(5)) - 1]!;
}

export function periodBuckets({ year, month }: Period, monthly: [string, unknown][]) {
    const daily = month !== "all";
    const count = daily ? new Date(Number(year), Number(month), 0).getDate() : 12;
    const keys =
        year === "all"
            ? monthly.map(([key]) => key)
            : Array.from(
                  { length: count },
                  (_, i) =>
                      `${daily ? `${year}-${month}` : year}-${String(i + 1).padStart(2, "0")}`,
              );
    return keys;
}

export function PeriodControls({
    period,
    onChange,
    years,
}: {
    period: Period;
    onChange: (period: Period) => void;
    years: string[];
}) {
    return (
        <div className="period-controls">
            <InlineSelect
                small
                value={period.year}
                data={[{ value: "all", label: "All years" }, ...years]}
                onChange={(year) =>
                    onChange({ year, month: year === "all" ? "all" : period.month })
                }
            />
            <InlineSelect
                small
                value={period.month}
                disabled={period.year === "all"}
                data={[
                    { value: "all", label: "All months" },
                    ...MONTHS_SHORT.map((label, i) => ({
                        label,
                        value: String(i + 1).padStart(2, "0"),
                    })),
                ]}
                onChange={(month) => onChange({ ...period, month })}
            />
        </div>
    );
}
