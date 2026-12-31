import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { BarChartProps, LineChartProps } from "@mantine/charts";

vi.mock("@mantine/charts", async (importOriginal) => {
    const actual = await importOriginal<typeof import("@mantine/charts")>();
    const empty = () => null;
    return {
        ...actual,
        AreaChart: empty,
        CompositeChart: empty,
        DonutChart: empty,
        // Keep the real chart-to-tooltip path, activating January without pointer geometry.
        BarChart: (props: BarChartProps) => (
            <actual.BarChart
                {...props}
                tooltipProps={{ ...props.tooltipProps, active: true, defaultIndex: 0 }}
            />
        ),
        LineChart: (props: LineChartProps) => (
            <actual.LineChart
                {...props}
                tooltipProps={{ ...props.tooltipProps, active: true, defaultIndex: 0 }}
            />
        ),
    };
});

import { StaticDashboard, useDashboardCards } from "./DashboardPage.jsx";
import { StaticAnalytics, useAnalyticsCards } from "./AnalyticsPage.jsx";

function DashboardPage(props: Parameters<typeof useDashboardCards>[0]) {
    const cards = useDashboardCards(props);
    return <StaticDashboard cards={cards} />;
}
function AnalyticsPage(props: Parameters<typeof useAnalyticsCards>[0]) {
    const cards = useAnalyticsCards(props);
    return <StaticAnalytics cards={cards} />;
}
import { computeRange } from "../engine/budget.js";
import { PALETTE } from "./chartTheme.js";
import { renderUI, resetStore, screen, seed, waitFor, within } from "../test/render.jsx";

beforeEach(() => {
    resetStore();
    vi.setSystemTime(new Date("2026-07-15T12:00:00Z"));
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1200);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(900);
});
afterEach(() => vi.useRealTimers());

function chartCard(title: string) {
    return screen.getByText(new RegExp(title)).closest<HTMLElement>(".chart-card")!;
}

async function tooltipFor(card: HTMLElement) {
    await waitFor(() => expect(card.querySelector(".mantine-ChartTooltip-tooltip")).not.toBeNull());
    return card.querySelector<HTMLElement>(".mantine-ChartTooltip-tooltip")!;
}

it("shows group names and formatted amounts in the dashboard tooltip", async () => {
    seed({
        groups: [
            { id: 88, name: "Household", kind: "expense" },
            { id: 89, name: "Travel", kind: "expense" },
        ],
        categories: [
            { id: 536, groupId: 88 },
            { id: 537, groupId: 89 },
        ],
        transactions: [
            { id: 1, categoryId: 536, amount: -1234500, date: "2026-01-10" },
            { id: 2, categoryId: 537, amount: -2345600, date: "2026-01-10" },
        ],
    });
    const { rerender } = renderUI(<DashboardPage firstYear={2026} lastYear={2026} />);

    const tooltip = await tooltipFor(chartCard("Expense structure by group"));
    expect(tooltip).toHaveTextContent("Household");
    expect(tooltip).toHaveTextContent("Travel");
    expect(tooltip).toHaveTextContent("12 345 ₽");
    expect(tooltip).toHaveTextContent("23 456 ₽");
    expect(tooltip).not.toHaveTextContent(/g88|g89/);
    rerender(<DashboardPage firstYear={2026} lastYear={2026} />);
    expect(await tooltipFor(chartCard("Expense structure by group"))).toBe(tooltip);
});

it.each(["expense", "income"] as const)(
    "shows disambiguated %s categories and Other in stacked and line tooltips",
    async (kind) => {
        const categories = [
            { id: 536, groupId: 88, name: "Shared" },
            { id: 537, groupId: 89, name: "Shared" },
            ...Array.from({ length: PALETTE.length }, (_, i) => ({
                id: 600 + i,
                groupId: 88,
                name: `Category ${i}`,
            })),
        ];
        const snapshot = seed({
            groups: [
                { id: 88, name: "Household", kind },
                { id: 89, name: "Travel", kind },
            ],
            categories,
            transactions: categories.map((category, i) => ({
                id: i + 1,
                categoryId: category.id,
                date: "2026-01-10",
                amount: (kind === "expense" ? -1 : 1) * (i < 2 ? 1234500 : (i + 1) * 100),
            })),
        });
        const { user } = renderUI(
            <AnalyticsPage
                firstYear={2026}
                lastYear={2026}
                results={computeRange(snapshot, 2026, 2026)}
            />,
        );
        const card = chartCard(
            kind === "expense" ? "Categories through the year" : "Income sources through the year",
        );
        const expectLabels = async () => {
            const tooltip = await tooltipFor(card);
            expect(tooltip).toHaveTextContent("Shared · Household");
            expect(tooltip).toHaveTextContent("Shared · Travel");
            expect(within(tooltip).getByText("Other")).toBeInTheDocument();
            expect(tooltip).toHaveTextContent("12 345 ₽");
            expect(tooltip).not.toHaveTextContent(/cat-\d+|\bother\b/);
        };

        await expectLabels();
        await user.click(within(card).getByRole("button", { name: "Stacked" }));
        await user.click(screen.getByRole("option", { name: "Lines" }));
        await expectLabels();
    },
);
