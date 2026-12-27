import { useAnalyticsReport, ALL_TIME } from "./useAnalyticsReport.js";
import { spendingCharts } from "./SpendingCharts.jsx";
import { planningCharts } from "./PlanningCharts.jsx";
import { Kpi, WidgetGrid } from "./WidgetGrid.jsx";
import { widgetCard } from "./widgetCard.js";
import InlineSelect from "../ui/InlineSelect.jsx";
import { rub } from "../format.js";
import "./dashboard.css";
import "./analytics.css";
export { perRowColor } from "./SpendingCharts.jsx";

export function useAnalyticsCards(props: Parameters<typeof useAnalyticsReport>[0]) {
    const report = useAnalyticsReport(props);
    const { year, setYear, years, totals, incomeMonths, discipline } = report;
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
            ...planningCharts(report),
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
