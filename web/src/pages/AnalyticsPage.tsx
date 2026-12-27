import { useAnalyticsReport, ALL_TIME, CATEGORY_LIMIT } from "./useAnalyticsReport.js";
import { spendingCharts, perRowColor } from "./SpendingCharts.jsx";
import { Kpi, WidgetGrid } from "./WidgetGrid.jsx";
import { widgetCard } from "./widgetCard.js";
import { useState } from "react";
import { Tooltip } from "@mantine/core";
import { BarChart, LineChart } from "@mantine/charts";
import InlineSelect from "../ui/InlineSelect.jsx";
import { ChartBoundary, observeChartWidth } from "../components/ChartCard.jsx";
import { MoneyChartTooltip } from "../components/ChartTooltip.jsx";
import { rub, MONTHS_SHORT, normalizeKop } from "../format.js";
import { disciplineMatrix } from "../engine/analytics.js";
import { SERIES, cartesian } from "./chartTheme.js";
import "./dashboard.css";
import "./analytics.css";
export { perRowColor } from "./SpendingCharts.jsx";

const SHAPES = [
    { value: "stacked", label: "Stacked" },
    { value: "lines", label: "Lines" },
];

export function useAnalyticsCards(props: Parameters<typeof useAnalyticsReport>[0]) {
    const report = useAnalyticsReport(props);
    const {
        year,
        setYear,
        years,
        totals,
        incomeMonths,
        discipline,
        fullHistory,
        catShape,
        setCatShape,
        incomeShape,
        setIncomeShape,
        selectedYears,
        planFact,
        yoy,
        incomeYoy,
        byCategory,
        incomeByCategory,
    } = report;
    return {
        heading: (
            <h2 className="section-title">
                Yearly analytics
                <InlineSelect value={year} onChange={setYear} data={[ALL_TIME, ...years]} />
            </h2>
        ),
        metrics: {
            income: widgetCard(
                112,
                90,
                <Kpi label="Income" value={`${rub(totals?.income ?? 0)} ₽`} sub={year} />,
            ),
            average: widgetCard(
                112,
                90,
                <Kpi
                    label="Avg income / month"
                    value={`${rub(Math.round((totals?.income ?? 0) / incomeMonths))} ₽`}
                    color="var(--m-income)"
                    sub={`${incomeMonths} month${incomeMonths === 1 ? "" : "s"}`}
                />,
            ),
            expenses: widgetCard(
                112,
                90,
                <Kpi label="Expenses" value={`${rub(totals?.expense ?? 0)} ₽`} sub={year} />,
            ),
            saved: widgetCard(
                112,
                90,
                <Kpi
                    label="Net saved"
                    value={`${rub(totals?.net ?? 0)} ₽`}
                    color={(totals?.net ?? 0) >= 0 ? "var(--m-income)" : "var(--m-expense)"}
                    sub={year}
                />,
            ),
            rate: widgetCard(
                112,
                90,
                <Kpi
                    label="Savings rate"
                    value={totals?.savingsRate != null ? `${totals.savingsRate.toFixed(0)}%` : "—"}
                    color={(totals?.savingsRate ?? 0) >= 0 ? "var(--m-income)" : "var(--m-expense)"}
                    sub={year}
                />,
            ),
            hit: widgetCard(
                112,
                90,
                <Kpi
                    label="Budget hit rate"
                    value={discipline.hitRate != null ? `${discipline.hitRate.toFixed(0)}%` : "—"}
                    color={
                        (discipline.hitRate ?? 0) >= 80
                            ? "var(--m-income)"
                            : (discipline.hitRate ?? 0) >= 60
                              ? "var(--m-warning)"
                              : "var(--m-expense)"
                    }
                    sub="category-months within budget"
                />,
            ),
            over: widgetCard(
                112,
                90,
                <Kpi
                    label="Over budget"
                    value={`${rub(discipline.totalOverrun)} ₽`}
                    color={discipline.totalOverrun > 0 ? "var(--m-expense)" : "var(--m-text-faint)"}
                    sub={
                        discipline.worst
                            ? `worst: ${discipline.worst.category.name}`
                            : "no overruns"
                    }
                />,
            ),
        },
        charts: {
            plan: widgetCard(
                320,
                245,
                <div className="card chart-card chart-card_wide">
                    <div className="chart-card__head">
                        <div className="chart-card__title">Plan vs fact · {year}</div>
                    </div>
                    <div ref={observeChartWidth} className="chart-card__body">
                        <ChartBoundary>
                            <BarChart
                                h="100%"
                                data={planFact.data}
                                dataKey="month"
                                series={[
                                    { name: "Budgeted", color: SERIES.hint },
                                    { name: "Spent", color: SERIES.accent },
                                ]}
                                withLegend
                                barProps={(series) =>
                                    series.name === "Spent"
                                        ? { shape: perRowColor("spentColor") }
                                        : {}
                                }
                                {...cartesian}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    </div>
                </div>,
            ),
            categories: widgetCard(
                420,
                275,
                <div className="card chart-card chart-card_wide">
                    <div className="chart-card__head">
                        <div className="chart-card__title">
                            {fullHistory ? "Categories by year" : "Categories through the year"} ·{" "}
                            {year}
                            <span className="chart-card__hint">
                                {" "}
                                · every {fullHistory ? "year" : "month"}, top {CATEGORY_LIMIT}{" "}
                                categories
                            </span>
                        </div>
                        <InlineSelect small value={catShape} onChange={setCatShape} data={SHAPES} />
                    </div>
                    <div ref={observeChartWidth} className="chart-card__body chart-card__body_tall">
                        {byCategory.hasData ? (
                            <ChartBoundary>
                                {catShape === "stacked" ? (
                                    <BarChart
                                        h="100%"
                                        data={byCategory.data}
                                        dataKey="month"
                                        series={byCategory.series}
                                        type="stacked"
                                        withLegend
                                        {...cartesian}
                                        tooltipProps={{
                                            content: (
                                                <MoneyChartTooltip series={byCategory.series} />
                                            ),
                                        }}
                                    />
                                ) : (
                                    <LineChart
                                        h="100%"
                                        data={byCategory.data}
                                        dataKey="month"
                                        series={byCategory.series}
                                        withDots={false}
                                        connectNulls={false}
                                        withLegend
                                        {...cartesian}
                                        tooltipProps={{
                                            content: (
                                                <MoneyChartTooltip series={byCategory.series} />
                                            ),
                                        }}
                                    />
                                )}
                            </ChartBoundary>
                        ) : (
                            <div className="chart-card__empty">
                                No categorized expenses in {year}
                            </div>
                        )}
                    </div>
                </div>,
            ),
            sources: widgetCard(
                400,
                275,
                <div className="card chart-card chart-card_wide">
                    <div className="chart-card__head">
                        <div className="chart-card__title">
                            {fullHistory
                                ? "Income sources by year"
                                : "Income sources through the year"}{" "}
                            · {year}
                            <span className="chart-card__hint">
                                {" "}
                                · every {fullHistory ? "year" : "month"}, top {CATEGORY_LIMIT}{" "}
                                sources
                            </span>
                        </div>
                        <InlineSelect
                            small
                            value={incomeShape}
                            onChange={setIncomeShape}
                            data={SHAPES}
                        />
                    </div>
                    <div ref={observeChartWidth} className="chart-card__body chart-card__body_tall">
                        {incomeByCategory.hasData ? (
                            <ChartBoundary>
                                {incomeShape === "stacked" ? (
                                    <BarChart
                                        h="100%"
                                        data={incomeByCategory.data}
                                        dataKey="month"
                                        series={incomeByCategory.series}
                                        type="stacked"
                                        withLegend
                                        {...cartesian}
                                        tooltipProps={{
                                            content: (
                                                <MoneyChartTooltip
                                                    series={incomeByCategory.series}
                                                />
                                            ),
                                        }}
                                    />
                                ) : (
                                    <LineChart
                                        h="100%"
                                        data={incomeByCategory.data}
                                        dataKey="month"
                                        series={incomeByCategory.series}
                                        withDots={false}
                                        connectNulls={false}
                                        withLegend
                                        {...cartesian}
                                        tooltipProps={{
                                            content: (
                                                <MoneyChartTooltip
                                                    series={incomeByCategory.series}
                                                />
                                            ),
                                        }}
                                    />
                                )}
                            </ChartBoundary>
                        ) : (
                            <div className="chart-card__empty">No categorized income in {year}</div>
                        )}
                    </div>
                </div>,
            ),
            discipline: widgetCard(
                390,
                240,
                <div className="card chart-card chart-card_wide">
                    <div className="chart-card__head">
                        <div className="chart-card__title">
                            Budget discipline · {year}
                            <span className="chart-card__hint">
                                {" "}
                                · spent vs available, per envelope
                            </span>
                        </div>
                        <div className="disc-legend">
                            <span>
                                <i className="disc-swatch disc-swatch_ok" /> ≤ 100%
                            </span>
                            <span>
                                <i className="disc-swatch disc-swatch_warn" /> 100–120%
                            </span>
                            <span>
                                <i className="disc-swatch disc-swatch_over" /> &gt; 120%
                            </span>
                            <span>
                                <i className="disc-swatch disc-swatch_nobudget" /> unbudgeted spend
                            </span>
                        </div>
                    </div>
                    <DisciplineGrid rows={discipline.rows} year={year} years={selectedYears} />
                </div>,
            ),
            expensesYoY: widgetCard(
                285,
                225,
                <div className="card chart-card">
                    <div className="chart-card__head">
                        <div className="chart-card__title">Expenses year over year</div>
                    </div>
                    <div ref={observeChartWidth} className="chart-card__body">
                        <ChartBoundary>
                            <LineChart
                                h="100%"
                                data={yoy.data}
                                dataKey="month"
                                series={yoy.series}
                                withDots={false}
                                connectNulls={false}
                                lineProps={(s) => ({
                                    strokeWidth: s.name === yoy.current ? 2 : 1.5,
                                })}
                                {...cartesian}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    </div>
                </div>,
            ),
            incomeYoY: widgetCard(
                285,
                225,
                <div className="card chart-card">
                    <div className="chart-card__head">
                        <div className="chart-card__title">Income year over year</div>
                    </div>
                    <div ref={observeChartWidth} className="chart-card__body">
                        <ChartBoundary>
                            <LineChart
                                h="100%"
                                data={incomeYoy.data}
                                dataKey="month"
                                series={incomeYoy.series}
                                withDots={false}
                                connectNulls={false}
                                lineProps={(s) => ({
                                    strokeWidth: s.name === incomeYoy.current ? 2 : 1.5,
                                })}
                                {...cartesian}
                                tooltipProps={{ content: MoneyChartTooltip }}
                            />
                        </ChartBoundary>
                    </div>
                </div>,
            ),
            ...spendingCharts(report),
        },
    };
}
export default function AnalyticsPage(props: Parameters<typeof useAnalyticsCards>[0]) {
    const cards = useAnalyticsCards(props);
    return <StaticAnalytics cards={cards} />;
}
export function StaticAnalytics({ cards }: { cards: ReturnType<typeof useAnalyticsCards> }) {
    const { heading, metrics, charts } = cards;
    return (
        <div className="fade-in dash-section">
            {heading}
            <WidgetGrid metrics={metrics} charts={charts} />
        </div>
    );
}

type DisciplineRows = ReturnType<typeof disciplineMatrix>["rows"];
type DisciplineCell = DisciplineRows[number]["cells"][number];
type DisciplineCategory = DisciplineRows[number]["category"];

function DisciplineGrid({
    rows,
    year,
    years,
}: {
    rows: DisciplineRows;
    year: string;
    years: string[];
}) {
    const labels =
        year === ALL_TIME
            ? years.flatMap((y) => MONTHS_SHORT.map((m) => `${m} '${y.slice(2)}`))
            : MONTHS_SHORT;
    if (!rows.length) {
        return <div className="chart-card__empty">No budgeted envelopes in {year}</div>;
    }
    return (
        <DisciplineSurface key={year}>
            <table className="disc-grid">
                <thead>
                    <tr>
                        <th />
                        {labels.map((m) => (
                            <th key={m}>{m}</th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map(({ category, cells }) => (
                        <tr key={category.id}>
                            <td className="disc-grid__name">{category.name}</td>
                            {cells.map((cell, m) => (
                                <td key={m}>
                                    <div
                                        className={`disc-cell ${discClass(cell)}`}
                                        aria-label={discTitle(category, cell, labels[m]!)}
                                    />
                                </td>
                            ))}
                        </tr>
                    ))}
                </tbody>
            </table>
        </DisciplineSurface>
    );
}

// One floating layer for the whole heatmap, not one instance per category-month.
function DisciplineSurface({ children }: { children: React.ReactNode }) {
    const [target, setTarget] = useState<HTMLElement | null>(null);
    return (
        <div
            className="disc-wrap"
            onMouseOver={(e) => {
                setTarget(
                    e.target instanceof HTMLElement && e.target.matches(".disc-cell")
                        ? e.target
                        : null,
                );
            }}
            onMouseLeave={() => setTarget(null)}
            onScroll={({ currentTarget }) => {
                currentTarget.toggleAttribute("data-scrolled", currentTarget.scrollLeft > 0);
                setTarget(null);
            }}
        >
            {children}
            {target && <Tooltip opened target={target} label={target.getAttribute("aria-label")} />}
        </div>
    );
}

function discClass(cell: DisciplineCell) {
    if (cell.ratio == null) return "";
    if (cell.ratio === Infinity) return "disc-cell_nobudget";
    if (cell.ratio <= 1) return "disc-cell_ok";
    if (cell.ratio <= 1.2) return "disc-cell_warn";
    return "disc-cell_over";
}

function discTitle(category: DisciplineCategory, cell: DisciplineCell, label: string) {
    if (cell.ratio == null) return `${category.name} · ${label}: —`;
    const pct = cell.ratio === Infinity ? "no budget" : `${Math.round(cell.ratio * 100)}%`;
    // available is the envelope (this month's budget plus what carried over), so
    // spell the carry-over out whenever it differs from the plain budget line
    const carried =
        normalizeKop(cell.available) !== normalizeKop(cell.budgeted)
            ? ` · budgeted ${rub(cell.budgeted)} + carry-over`
            : "";
    return `${category.name} · ${label}: ${rub(cell.spent)} / ${rub(cell.available)} ₽ (${pct})${carried}`;
}
