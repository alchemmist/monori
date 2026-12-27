import { widgetCard } from "./widgetCard.js";
import { Tooltip } from "@mantine/core";
import { BarChart, LineChart } from "@mantine/charts";
import { Rectangle, type BarShapeProps } from "recharts";
import InlineSelect, { type SelectOption } from "../ui/InlineSelect.jsx";
import { ChartBoundary, observeChartWidth } from "../components/ChartCard.jsx";
import { MoneyChartTooltip } from "../components/ChartTooltip.jsx";
import { rub, money, fmtDate, normalizeKop } from "../format.js";
import { PALETTE, SERIES, cartesian } from "./chartTheme.js";
import "./dashboard.css";
import "./analytics.css";

import type { AnalyticsReport } from "./useAnalyticsReport.js";
const MERCHANT_AXIS_WIDTH = 150;
const MERCHANT_TICK_GAP = 6;

// per-bar color from a data-row field, so each bar's color is keyed by its own
// row (month/day) rather than its numeric value — Mantine's getBarColor only
// sees the value, which collides when two rows share the same amount.
export const perRowColor = (field: string) => (props: BarShapeProps) => {
    const payload: unknown = props.payload;
    const fill: unknown =
        typeof payload === "object" && payload != null && field in payload
            ? (Reflect.get(payload, field) as unknown)
            : undefined;
    const { fill: barFill, ...rest } = props;
    const chosen = typeof fill === "string" ? fill : barFill;
    if (typeof chosen !== "string") {
        return <Rectangle {...rest} />;
    }
    return <Rectangle {...rest} fill={chosen} />;
};

// Middle-ellipsis so long merchant names keep both ends legible (names that share
// a prefix — e.g. "Migration adjustment: …" — stay distinguishable by their tail).
const truncateMid = (s: string, max = 24) => {
    if (s.length <= max) return s;
    const head = Math.ceil((max - 1) / 2);
    const tail = max - 1 - head;
    return `${s.slice(0, head)}…${s.slice(s.length - tail)}`;
};

// A foreignObject gives the label a real CSS width. SVG text can paint outside its
// axis even when Recharts reserves a fixed width, which lets wide Cyrillic names
// escape the card and overlap the sidebar.
function MerchantTick({
    x = 0,
    y = 0,
    payload,
    titles,
}: {
    x?: number;
    y?: number;
    payload?: { value?: string | number };
    titles: Map<string, string>;
}) {
    const value = String(payload?.value ?? "");
    const full = titles.get(value) ?? value;
    return (
        <foreignObject
            x={x - MERCHANT_AXIS_WIDTH}
            y={y - 10}
            width={MERCHANT_AXIS_WIDTH - MERCHANT_TICK_GAP}
            height={20}
        >
            <Tooltip label={full}>
                <div className="merchant-tick" aria-label={full}>
                    {truncateMid(value)}
                </div>
            </Tooltip>
        </foreignObject>
    );
}

function ChartCategorySelect({
    value,
    onChange,
    data,
}: {
    value: string | null;
    onChange: (value: string) => void;
    data: SelectOption[];
}) {
    return (
        <InlineSelect
            small
            searchable
            placeholder="Category"
            value={value}
            onChange={onChange}
            data={data}
        />
    );
}

export function spendingCharts({
    year,
    fullHistory,
    setMerchantCategory,
    setHistoryCategory,
    categoryOptions,
    selectedMerchantCategory,
    selectedHistoryCategory,
    categoryMerchants,
    categoryMerchantTitles,
    categoryHistory,
    perYear,
    incomeMonths,
    weekdayData,
    domData,
    merchants,
    merchantTitles,
    merchantsData,
    stats,
    income,
}: AnalyticsReport) {
    return {
        spending: widgetCard(
            370,
            250,
            <div className="card chart-card chart-card_wide">
                <div className="chart-card__head">
                    <div className="chart-card__title">Category spending · all time</div>
                    <ChartCategorySelect
                        value={selectedHistoryCategory?.value ?? null}
                        onChange={setHistoryCategory}
                        data={categoryOptions}
                    />
                </div>
                <div ref={observeChartWidth} className="chart-card__body">
                    {selectedHistoryCategory && categoryHistory.length > 0 ? (
                        <ChartBoundary>
                            <LineChart
                                h="100%"
                                data={categoryHistory}
                                dataKey="month"
                                series={[
                                    {
                                        name: "Spent",
                                        label: selectedHistoryCategory.label,
                                        color: SERIES.accent,
                                    },
                                    ...(categoryHistory.length > 1
                                        ? [
                                              {
                                                  name: "Trend",
                                                  color: SERIES.secondary,
                                                  strokeDasharray: "6 4",
                                              },
                                          ]
                                        : []),
                                ]}
                                withDots={categoryHistory.length === 1}
                                {...cartesian}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    ) : (
                        <div className="chart-card__empty">
                            {selectedHistoryCategory
                                ? "No categorized expenses in this category"
                                : "Pick a category to see its spending history"}
                        </div>
                    )}
                </div>
            </div>,
        ),
        report: widgetCard(
            400,
            205,
            <div className="card chart-card chart-card_wide">
                <div className="chart-card__head">
                    <div className="chart-card__title">Yearly report · all time</div>
                </div>
                <div className="chart-card__body chart-card__body_auto">
                    <table className="report-table">
                        <thead>
                            <tr>
                                <th>Year</th>
                                <th>Income</th>
                                <th>Expenses</th>
                                <th>Net</th>
                                <th>Rate</th>
                                <th>Avg/mo</th>
                            </tr>
                        </thead>
                        <tbody>
                            {perYear.map((r) => (
                                <tr
                                    key={r.year}
                                    className={r.year === year ? "report-table__row_current" : ""}
                                >
                                    <td>{r.year}</td>
                                    <td className="num">{rub(r.income)}</td>
                                    <td className="num">{rub(r.expense)}</td>
                                    <td
                                        className="num"
                                        style={{
                                            color:
                                                normalizeKop(r.net) >= 0
                                                    ? "var(--m-income)"
                                                    : "var(--m-expense)",
                                        }}
                                    >
                                        {rub(r.net)}
                                    </td>
                                    <td className="num">
                                        {r.savingsRate != null
                                            ? `${r.savingsRate.toFixed(0)}%`
                                            : "—"}
                                    </td>
                                    <td className="num">{rub(r.avgExpense)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            </div>,
        ),
        weekday: widgetCard(
            220,
            185,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Spending by weekday · {year}</div>
                    <span className="chart-card__hint">
                        % of {fullHistory ? "overall" : "year"} total
                    </span>
                </div>
                <div ref={observeChartWidth} className="chart-card__body">
                    <ChartBoundary>
                        <BarChart
                            h="100%"
                            data={weekdayData}
                            dataKey="day"
                            series={[{ name: "Share", color: PALETTE[0]! }]}
                            barProps={{ shape: perRowColor("color") }}
                            unit="%"
                            {...cartesian}
                        />
                    </ChartBoundary>
                </div>
            </div>,
        ),
        day: widgetCard(
            280,
            200,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Spending by day of month · {year}</div>
                </div>
                <div ref={observeChartWidth} className="chart-card__body">
                    <ChartBoundary>
                        <BarChart
                            h="100%"
                            data={domData}
                            dataKey="day"
                            series={[{ name: "Spent", color: PALETTE[0]! }]}
                            gridAxis="x"
                            {...cartesian}
                            tooltipProps={{ content: MoneyChartTooltip }}
                        />
                    </ChartBoundary>
                </div>
            </div>,
        ),
        merchants: widgetCard(
            310,
            250,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Top merchants · {year}</div>
                </div>
                <div ref={observeChartWidth} className="chart-card__body">
                    {merchants.length ? (
                        <ChartBoundary>
                            <BarChart
                                h="100%"
                                orientation="vertical"
                                data={merchantsData}
                                dataKey="name"
                                series={[{ name: "Spent", color: SERIES.accent }]}
                                {...cartesian}
                                yAxisProps={{
                                    width: MERCHANT_AXIS_WIDTH,
                                    interval: 0,
                                    tick: <MerchantTick titles={merchantTitles} />,
                                }}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    ) : (
                        <div className="chart-card__empty">No categorized expenses in {year}</div>
                    )}
                </div>
            </div>,
        ),
        byCategory: widgetCard(
            320,
            280,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Top merchants by category · {year}</div>
                    <ChartCategorySelect
                        value={selectedMerchantCategory?.value ?? null}
                        onChange={setMerchantCategory}
                        data={categoryOptions}
                    />
                </div>
                <div ref={observeChartWidth} className="chart-card__body">
                    {selectedMerchantCategory && categoryMerchants.length > 0 ? (
                        <ChartBoundary>
                            <BarChart
                                h="100%"
                                orientation="vertical"
                                data={categoryMerchants.map((merchant) => ({
                                    name: merchant.name,
                                    Spent: merchant.total / 100,
                                }))}
                                dataKey="name"
                                series={[{ name: "Spent", color: SERIES.accent }]}
                                {...cartesian}
                                yAxisProps={{
                                    width: MERCHANT_AXIS_WIDTH,
                                    interval: 0,
                                    tick: <MerchantTick titles={categoryMerchantTitles} />,
                                }}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    ) : (
                        <div className="chart-card__empty">
                            {selectedMerchantCategory
                                ? `No categorized expenses in this category in ${year}`
                                : "Pick a category to see its top merchants"}
                        </div>
                    )}
                </div>
            </div>,
        ),
        transactions: widgetCard(
            205,
            235,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Transaction stats · {year}</div>
                </div>
                <div className="chart-card__body chart-card__body_auto">
                    <div className="stat-list">
                        <div className="stat-list__row">
                            <span>Expense transactions</span>
                            <span className="num">{stats.count}</span>
                        </div>
                        <div className="stat-list__row">
                            <span>Median expense</span>
                            <span className="num">{money(stats.median)}</span>
                        </div>
                        <div className="stat-list__row">
                            <span>Per month</span>
                            <span className="num">
                                {(stats.count / (fullHistory ? incomeMonths : 12)).toFixed(0)}
                            </span>
                        </div>
                        {stats.largest && (
                            <div className="stat-list__row stat-list__row_tall">
                                <span>
                                    Largest expense
                                    <div className="stat-list__hint">
                                        {stats.largest.description.slice(0, 48)} ·{" "}
                                        {fmtDate(stats.largest.date)}
                                    </div>
                                </span>
                                <span className="num" style={{ color: "var(--m-expense)" }}>
                                    {money(stats.largest.amount)}
                                </span>
                            </div>
                        )}
                    </div>
                </div>
            </div>,
        ),
        incomeStats: widgetCard(
            205,
            235,
            <div className="card chart-card">
                <div className="chart-card__head">
                    <div className="chart-card__title">Income stats · {year}</div>
                </div>
                <div className="chart-card__body chart-card__body_auto">
                    <div className="stat-list">
                        <div className="stat-list__row">
                            <span>Income transactions</span>
                            <span className="num">{income.count}</span>
                        </div>
                        <div className="stat-list__row">
                            <span>Median income</span>
                            <span className="num">{money(income.median)}</span>
                        </div>
                        <div className="stat-list__row">
                            <span>Per month</span>
                            <span className="num">
                                {(income.count / (fullHistory ? incomeMonths : 12)).toFixed(0)}
                            </span>
                        </div>
                        {income.largest && (
                            <div className="stat-list__row stat-list__row_tall">
                                <span>
                                    Largest income
                                    <div className="stat-list__hint">
                                        {income.largest.description.slice(0, 48)} ·{" "}
                                        {fmtDate(income.largest.date)}
                                    </div>
                                </span>
                                <span className="num" style={{ color: "var(--m-income)" }}>
                                    {money(income.largest.amount)}
                                </span>
                            </div>
                        )}
                    </div>
                </div>
            </div>,
        ),
    };
}
