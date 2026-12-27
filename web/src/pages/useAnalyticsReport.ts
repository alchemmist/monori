import { reportDate } from "../demo/reportDate.js";
import { useReportFilter } from "./useReportFilter.js";
import { scopedReport } from "../engine/ledger.js";
import { useMemo, useState } from "react";
import { useStore } from "../store.js";
import { MONTHS_SHORT } from "../format.js";
import {
    monthlySeries,
    yearTotals,
    weekdayProfile,
    dayOfMonthProfile,
    topMerchants,
    txStats,
    incomeStats,
    disciplineMatrix,
    categoryYearMatrix,
    categoryMonthlySeries,
} from "../engine/analytics.js";
import { PALETTE, SERIES, buildCategoryColors } from "./chartTheme.js";
import "./dashboard.css";
import "./analytics.css";
import { project, number, ratio } from "../engine/kernel.js";
import { type BudgetYearResult } from "../engine/budget.js";
import type { Id, Snapshot } from "../types.js";

export const ALL_TIME = "All time";
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

// how many categories the year-by-category chart names before the rest are
// folded into a neutral "Other" — one per palette hue, so no two stacked bands
// of a month can share a color and the legend stays a lookup table
export const CATEGORY_LIMIT = PALETTE.length;

function categoryChartData(
    snapshot: Snapshot,
    year: string | string[],
    now: Date,
    kind: "expense" | "income",
    colors: ReadonlyMap<Id, string>,
) {
    const rows = categoryYearMatrix(snapshot, year, { limit: CATEGORY_LIMIT, kind });
    const groupName = new Map(snapshot.groups.map((g) => [g.id, g.name]));
    const seen = new Map<string, number>();
    for (const r of rows) seen.set(r.name, (seen.get(r.name) ?? 0) + 1);
    const named = rows.map((r) => ({
        ...r,
        key: r.id == null ? "other" : `cat-${r.id}`,
        label:
            r.id != null && (seen.get(r.name) ?? 0) > 1
                ? `${r.name} · ${r.groupId == null ? "Other" : groupName.get(r.groupId)}`
                : r.name,
    }));
    const labels = Array.isArray(year) ? year : MONTHS_SHORT;
    const blankAfter = year === String(now.getFullYear()) ? now.getMonth() : Infinity;
    const data = labels.map((mo, m) => {
        const row: Record<string, string | number | null> = { month: mo };
        for (const r of named) {
            row[r.key] = m > blankAfter ? null : Math.round(r.monthly[m]! / 100);
        }
        return row;
    });
    const series = named.map((r) => ({
        name: r.key,
        label: r.label,
        color: r.id == null ? SERIES.hint : colors.get(r.id)!,
    }));
    return { data, series, hasData: named.length > 0 };
}

// Least-squares fit over consecutive months, including zero-spending months.
function withSpendingTrend(rows: { month: string; Spent: number }[]) {
    if (rows.length < 2) return rows;
    const center = (rows.length - 1) / 2;
    const mean = rows.reduce((sum, row) => sum + row.Spent, 0) / rows.length;
    let covariance = 0;
    let variance = 0;
    rows.forEach(({ Spent }, index) => {
        covariance += (index - center) * (Spent - mean);
        variance += (index - center) ** 2;
    });
    const slope = covariance / variance;
    return rows.map((row, index) => ({ ...row, Trend: mean + slope * (index - center) }));
}

function useChartCategory(key: string) {
    const [category, setCategory] = useReportFilter(() => {
        try {
            return localStorage.getItem(key) ?? "";
        } catch {
            return "";
        }
    });
    function select(value: string) {
        setCategory(value);
        try {
            localStorage.setItem(key, value);
        } catch {
            // Keep the selection in memory when storage is unavailable.
        }
    }
    return [category, select] as const;
}

/** Annual report: planning discipline, year-over-year shape, spending patterns. */
export function useAnalyticsReport({
    owner = "default",
    results,
    firstYear,
    lastYear,
}: {
    owner?: string;
    results: Map<number, BudgetYearResult>;
    firstYear: number;
    lastYear: number;
}) {
    const ledger = useStore((s) => s.snapshot);
    if (!ledger) throw new Error("Analytics requires a loaded snapshot");
    const now = useMemo(() => reportDate(ledger.demoAsOf), [ledger.demoAsOf]);
    const [year, setYear] = useReportFilter(String(now.getFullYear()));
    const fullHistory = year === ALL_TIME;
    // Align all history queries with the final month included in the budget.
    const snapshot = useMemo(() => {
        if (!fullHistory) return ledger;
        const year = now.getFullYear();
        const month = now.getMonth() + 1;
        const lastDay = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
        return scopedReport(ledger, { reportAsOf: lastDay });
    }, [ledger, fullHistory, now]);
    // Profile and merchant queries match ISO date prefixes.
    const prefix = fullHistory ? "" : year;
    const [catShape, setCatShape] = useState("stacked");
    const [incomeShape, setIncomeShape] = useState("stacked");
    const [merchantCategory, setMerchantCategory] = useChartCategory(
        `monori.dashboard.merchantCategory.${owner}`,
    );
    const [historyCategory, setHistoryCategory] = useChartCategory(
        `monori.dashboard.historyCategory.${owner}`,
    );
    const categoryOptions = useMemo(
        () =>
            snapshot.categories
                .filter((category) =>
                    snapshot.groups.some(
                        (group) => group.id === category.groupId && group.kind !== "income",
                    ),
                )
                .map((category) => ({
                    value: String(category.id),
                    label: category.name,
                })),
        [snapshot.categories, snapshot.groups],
    );
    const selectedMerchantCategory = categoryOptions.find(
        (option) => option.value === merchantCategory,
    );
    const selectedHistoryCategory = categoryOptions.find(
        (option) => option.value === historyCategory,
    );
    const categoryMerchants = useMemo(
        () => (merchantCategory ? topMerchants(snapshot, prefix, 10, +merchantCategory) : []),
        [snapshot, prefix, merchantCategory],
    );
    const categoryMerchantTitles = useMemo(
        () => new Map(categoryMerchants.map((merchant) => [merchant.name, merchant.fullName])),
        [categoryMerchants],
    );
    const categoryHistory = useMemo(
        () =>
            historyCategory
                ? withSpendingTrend(
                      categoryMonthlySeries(snapshot, +historyCategory).map((row) => ({
                          month: row.month,
                          Spent: row.total / 100,
                      })),
                  )
                : [],
        [snapshot, historyCategory],
    );

    const years = useMemo(() => {
        const options: string[] = [];
        for (let y = firstYear; y <= Math.min(lastYear, now.getFullYear()); y++)
            options.push(String(y));
        return options;
    }, [firstYear, lastYear, now]);
    const monthly = useMemo(() => monthlySeries(snapshot), [snapshot]);
    const selectedYears = useMemo(() => {
        if (!fullHistory) return [year];
        // The year picker also contains empty planning years before the ledger starts.
        const firstEntry = Number(monthly[0]?.[0].slice(0, 4) ?? now.getFullYear());
        const start = snapshot.budgets.reduce(
            (min, b) => (b.amount === 0 ? min : Math.min(min, b.year)),
            Math.min(firstEntry, now.getFullYear()),
        );
        return years.filter((y) => Number(y) >= start);
    }, [fullHistory, years, year, monthly, snapshot.budgets, now]);
    const perYear = useMemo(() => yearTotals(monthly), [monthly]);
    const totals = useMemo(() => {
        if (!fullHistory) return perYear.find((r) => r.year === year);
        const total = project(snapshot).analytics.totals;
        return {
            income: number(total.income),
            expense: number(total.expense),
            net: number(total.net),
            savingsRate: total.savings ? ratio(total.savings)! * 100 : null,
        };
    }, [fullHistory, perYear, year, snapshot]);
    const firstMonth = monthly[0]?.[0];
    const incomeMonths = fullHistory
        ? firstMonth != null
            ? Math.max(
                  1,
                  (now.getFullYear() - Number(firstMonth.slice(0, 4))) * 12 +
                      now.getMonth() +
                      2 -
                      Number(firstMonth.slice(5)),
              )
            : 1
        : +year === now.getFullYear()
          ? now.getMonth() + 1
          : 12;

    const budgets = useMemo(
        () =>
            selectedYears.map((y) => {
                const res = results.get(+y);
                if (!res) throw new Error(`Missing budget result for ${y}`);
                return res;
            }),
        [results, selectedYears],
    );
    const discipline = useMemo(() => {
        const upToMonth = selectedYears.at(-1) === String(now.getFullYear()) ? now.getMonth() : 11;
        return disciplineMatrix(budgets, snapshot.categories, snapshot.groups, {
            upToMonth,
        });
    }, [budgets, snapshot, now, selectedYears]);

    const planFact = useMemo(() => {
        const point = (month: string, budget: number, expense: number) => {
            const spent = Math.round(expense / 100);
            const budgeted = Math.round(budget / 100);
            return {
                month,
                Budgeted: budgeted,
                Spent: spent,
                spentColor: spent > budgeted ? SERIES.expense : SERIES.accent,
            };
        };
        if (fullHistory) {
            return {
                data: budgets.map((res) => {
                    const end = res.year === now.getFullYear() ? now.getMonth() + 1 : 12;
                    const budget = res.budgetedTotal
                        .slice(0, end)
                        .reduce((sum, value) => sum + value, 0);
                    return point(
                        String(res.year),
                        budget,
                        perYear.find((r) => +r.year === res.year)?.expense ?? 0,
                    );
                }),
            };
        }
        const data = MONTHS_SHORT.map((mo, m) => {
            const v = monthly.find(([k]) => k === `${year}-${String(m + 1).padStart(2, "0")}`);
            return point(mo, budgets[0]!.budgetedTotal[m]!, v?.[1].expense ?? 0);
        });
        return { data };
    }, [fullHistory, budgets, monthly, now, perYear, year]);

    // Year over year: monthly expenses, selected year vs two previous (older recede)
    const [yoy, incomeYoy] = useMemo(() => {
        const values = new Map(monthly);
        const comparison = (kind: "income" | "expense") => {
            const yrs = fullHistory
                ? selectedYears.map(Number)
                : [+year - 2, +year - 1, +year].filter((y) => y >= firstYear);
            const dims = [
                SERIES.hint,
                SERIES.secondary,
                kind === "income" ? SERIES.income : SERIES.accent,
            ];
            const data = MONTHS_SHORT.map((mo, m) => {
                const row: Record<string, string | number | null> = { month: mo };
                for (const y of yrs) {
                    const v = values.get(`${y}-${String(m + 1).padStart(2, "0")}`);
                    row[String(y)] = v ? Math.round(v[kind] / 100) : null;
                }
                return row;
            });
            const series = yrs.map((y, i) => ({
                name: String(y),
                color: fullHistory ? PALETTE[i % PALETTE.length]! : dims[i + (3 - yrs.length)]!,
            }));
            return { data, series, current: String(yrs.at(-1)) };
        };
        return [comparison("expense"), comparison("income")] as const;
    }, [monthly, year, fullHistory, selectedYears, firstYear]);

    const categoryColors = useMemo(() => buildCategoryColors(ledger), [ledger]);
    const byCategory = useMemo(() => {
        return categoryChartData(
            snapshot,
            fullHistory ? selectedYears : year,
            now,
            "expense",
            categoryColors,
        );
    }, [snapshot, fullHistory, selectedYears, year, now, categoryColors]);

    const incomeByCategory = useMemo(() => {
        return categoryChartData(
            snapshot,
            fullHistory ? selectedYears : year,
            now,
            "income",
            categoryColors,
        );
    }, [snapshot, fullHistory, selectedYears, year, now, categoryColors]);

    const weekdayData = useMemo(() => {
        const sums = weekdayProfile(snapshot, prefix);
        const total = sums.reduce((s, v) => s + v, 0) || 1;
        return sums.map((v, i) => ({
            day: WEEKDAYS[i],
            Share: Math.round((v / total) * 100),
            color: i >= 5 ? SERIES.accent : PALETTE[0],
        }));
    }, [snapshot, prefix]);

    const domData = useMemo(() => {
        const sums = dayOfMonthProfile(snapshot, prefix);
        return sums.map((v, i) => ({ day: String(i + 1), Spent: Math.round(v / 100) }));
    }, [snapshot, prefix]);

    const merchants = useMemo(() => topMerchants(snapshot, prefix, 10), [snapshot, prefix]);
    const merchantTitles = useMemo(
        () => new Map(merchants.map((merchant) => [merchant.name, merchant.fullName])),
        [merchants],
    );
    const merchantsData = useMemo(
        () => merchants.map((m) => ({ name: m.name, Spent: Math.round(m.total / 100) })),
        [merchants],
    );

    const stats = useMemo(() => txStats(snapshot, prefix), [snapshot, prefix]);
    const income = useMemo(() => incomeStats(snapshot, prefix), [snapshot, prefix]);

    return {
        year,
        setYear,
        fullHistory,
        catShape,
        setCatShape,
        incomeShape,
        setIncomeShape,
        setMerchantCategory,
        setHistoryCategory,
        categoryOptions,
        selectedMerchantCategory,
        selectedHistoryCategory,
        categoryMerchants,
        categoryMerchantTitles,
        categoryHistory,
        years,
        selectedYears,
        perYear,
        totals,
        incomeMonths,
        discipline,
        planFact,
        yoy,
        incomeYoy,
        byCategory,
        incomeByCategory,
        weekdayData,
        domData,
        merchants,
        merchantTitles,
        merchantsData,
        stats,
        income,
    };
}
export type AnalyticsReport = ReturnType<typeof useAnalyticsReport>;
