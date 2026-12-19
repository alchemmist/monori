import { z } from "zod";
import { balances, project, number, ratio, utility, period, annual, fraction } from "./kernel.js";
import type { Category, CategoryGroup, Id, Snapshot } from "../types.js";
import { type BudgetYearResult } from "./budget.js";

export interface MonthlyValue {
    income: number;
    expense: number;
}

export type MonthlySeries = Array<[string, MonthlyValue]>;

export interface CategoryMatrixRow {
    id: Id | null;
    groupId: Id | null;
    name: string;
    monthly: number[];
    total: number;
}

interface CategoryTotal {
    id: Id;
    groupId: Id;
    name: string;
    total: number;
}

interface LargestTransaction {
    amount: number;
    description: string;
    date: string;
}

interface DisciplineCell {
    budgeted: number;
    available: number;
    spent: number;
    ratio: number | null;
}

function report(snapshot: Snapshot, year = "", limit = 10, category?: Id) {
    return project(snapshot, {
        ...(year ? { from: `${year}-01`, through: `${year}-12` } : {}),
        limit: Number.isFinite(limit) ? limit : snapshot.categories.length,
        ...(category === undefined ? {} : { category }),
    }).analytics;
}
export function accountBalances(snapshot: Snapshot) {
    const accounts = balances(snapshot);
    return new Map(
        (Array.isArray(snapshot.accounts) ? snapshot.accounts : []).map((a) => [
            a.id,
            number(accounts[a.id]!.accepted),
        ]),
    );
}
export function monthlySeries(snapshot: Snapshot): MonthlySeries {
    return Object.entries(report(snapshot).monthly).map(([p, v]) => [
        p,
        { income: number(v.income), expense: number(v.expense) },
    ]);
}
export function categoryMonthlySeries(snapshot: Snapshot, id: Id) {
    const a = report(snapshot, "", Infinity);
    if (!a.expense_matrix.top.includes(String(id))) return [];
    return Object.entries(a.categories[id]!.months).map(([month, total]) => ({
        month,
        total: number(total),
    }));
}
export function yearTotals(monthly: MonthlySeries) {
    const years = utility(annual, {
        annual: Object.fromEntries(monthly.map(([k, m]) => [k, [m.income, m.expense]])),
    });
    return Object.entries(years).map(([year, v]) => ({
        year,
        income: number(v.income),
        expense: number(v.expense),
        net: number(v.net),
        months: v.months,
        savingsRate: v.savings ? ratio(v.savings)! * 100 : null,
        avgExpense: ratio(v.average_expense) ?? 0,
    }));
}
export function weekdayProfile(snapshot: Snapshot, year: string) {
    return report(snapshot, year).expense.weekday.map(number);
}
export function dayOfMonthProfile(snapshot: Snapshot, year: string) {
    return report(snapshot, year).expense.day.map(number);
}
export function categoryYearMatrix(
    snapshot: Snapshot,
    year: string | string[],
    { limit = 8, kind = "expense" }: { limit?: number; kind?: "expense" | "income" } = {},
): CategoryMatrixRow[] {
    if (!year.length) return [];
    const years = Array.isArray(year) ? year : [year];
    const data = project(snapshot, {
        ...(year === "all" ? {} : { from: `${years[0]}-01`, through: `${years.at(-1)}-12` }),
        limit: Number.isFinite(limit) ? limit : snapshot.categories.length,
    }).analytics;
    const matrix = kind === "income" ? data.income_matrix : data.expense_matrix;
    const values = (months: Record<string, string>, annual: Record<string, string>) =>
        year === "all"
            ? []
            : Array.isArray(year)
              ? year.map((y) => number(annual[y] ?? "0"))
              : Array.from({ length: 12 }, (_, i) => number(months[period(+year, i + 1)] ?? "0"));
    const rows: CategoryMatrixRow[] = matrix.top.map((key) => {
        const c = snapshot.categories.find((cat) => cat.id === +key)!;
        const v = data.categories[key]!;
        return {
            id: c.id,
            groupId: c.groupId,
            name: c.name,
            monthly: values(v.months, v.years),
            total: number(v.total),
        };
    });
    if (Object.keys(matrix.other).length)
        rows.push({
            id: null,
            name: "Other",
            groupId: null,
            monthly: values(matrix.other, matrix.years),
            total: number(matrix.total),
        });
    return rows;
}
export function categoryTotals(
    snapshot: Snapshot,
    { kind = "expense" }: { kind?: "expense" | "income" } = {},
): CategoryTotal[] {
    const data = report(snapshot, "", Infinity);
    const matrix = kind === "income" ? data.income_matrix : data.expense_matrix;
    return matrix.top
        .map((id) => {
            const c = snapshot.categories.find((cat) => cat.id === +id)!;
            return {
                id: c.id,
                name: c.name,
                groupId: c.groupId,
                total: number(data.categories[id]!.total),
            };
        })
        .filter((r) => r.total > 0);
}
export function merchantKey(description: string) {
    return utility(z.string(), { merchant: description });
}
export function topMerchants(snapshot: Snapshot, year: string, limit = 10, categoryId?: Id) {
    if (categoryId !== undefined && !snapshot.categories.some((c) => c.id === categoryId))
        return [];
    return report(snapshot, year, limit, categoryId).expense.merchants.map((m) => ({
        ...m,
        total: number(m.total),
    }));
}
function stats(snapshot: Snapshot, year: string, kind: "expense" | "income") {
    const { count, median, largest } = report(snapshot, year)[kind];
    const item: LargestTransaction | null = largest
        ? {
              date: snapshot.transactions.find((t) => t.id === +largest.fact)?.date ?? largest.date,
              description: largest.description,
              amount: number(largest.amount),
          }
        : null;
    return { count, median: number(median), largest: item };
}
export function txStats(snapshot: Snapshot, year: string) {
    return stats(snapshot, year, "expense");
}
export function incomeStats(snapshot: Snapshot, year: string) {
    return stats(snapshot, year, "income");
}
export function disciplineMatrix(
    yearResult: BudgetYearResult | BudgetYearResult[],
    categories: Array<Pick<Category, "id" | "groupId" | "name">>,
    groups: CategoryGroup[],
    { upToMonth = 11 }: { upToMonth?: number } = {},
) {
    const results = Array.isArray(yearResult) ? yearResult : [yearResult];
    const rows = categories.map((category) => ({
        id: category.id,
        kind: groups.find((g) => g.id === category.groupId)?.kind,
        cells: results.flatMap((y) =>
            Array.from({ length: 12 }, (_, i) => {
                const cell = y.byCategory.get(category.id)?.[i];
                return [
                    cell?.budgeted ?? 0,
                    cell?.balance ?? 0,
                    cell?.outflows ?? 0,
                    y.net?.get(category.id)?.[i] ?? null,
                ];
            }),
        ),
    }));
    const data = utility(
        z.object({
            rows: z.array(
                z.object({
                    id: z.number().int(),
                    cells: z.array(
                        z.object({
                            budgeted: z.string(),
                            available: z.string(),
                            spent: z.string(),
                            ratio: fraction,
                            unfunded: z.boolean(),
                        }),
                    ),
                }),
            ),
            rate: fraction,
            total: z.string(),
            worst: z.object({ id: z.number().int(), overrun: z.string() }).nullable(),
        }),
        { discipline: { rows, through: (results.length - 1) * 12 + upToMonth } },
    );
    const category = (id: Id) => categories.find((c) => c.id === id)!;
    return {
        rows: data.rows.map((r) => ({
            category: category(r.id),
            cells: r.cells.map((c): DisciplineCell => ({
                budgeted: number(c.budgeted),
                available: number(c.available),
                spent: number(c.spent),
                ratio: c.unfunded ? Infinity : ratio(c.ratio),
            })),
        })),
        hitRate: data.rate ? ratio(data.rate)! * 100 : null,
        totalOverrun: number(data.total),
        worst: data.worst
            ? { category: category(data.worst.id), overrun: number(data.worst.overrun) }
            : null,
    };
}
