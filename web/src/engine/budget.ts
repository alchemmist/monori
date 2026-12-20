import { amounts, project, number, utility, period } from "./kernel.js";
import type { Account, BudgetCell, Category, Id, Snapshot, Transaction } from "../types.js";

type BudgetTransaction = Pick<Transaction, "date" | "amount" | "categoryId"> &
    Partial<Pick<Transaction, "id" | "refundOfId" | "transferId" | "splits">>;
type OpeningAccount = Pick<Account, "id" | "openingBalance"> &
    Partial<Pick<Account, "openingDate">>;
type AccountTransaction = Pick<Transaction, "accountId" | "date">;
type BudgetCategory = Pick<Category, "id" | "groupId">;

export interface BudgetMonth {
    budgeted: number;
    outflows: number;
    balance: number;
}

export interface BudgetYearResult {
    groups?: Map<Id, BudgetMonth[]>;
    net?: Map<Id, number[]>;
    year: number;
    byCategory: Map<Id, BudgetMonth[]>;
    income: number[];
    refunds: number[];
    budgetedTotal: number[];
    overspent: number[];
    cashDeficit: number[];
    available: number[];
}

export function txKey(year: number, month: number, categoryId: Id | null) {
    return `${year}-${month}-${categoryId}`;
}
export function monthKey(year: number, month: number) {
    return `${year}-${month}`;
}
function index(input: unknown) {
    return new Map(Object.entries(utility(amounts, input)).map(([key, v]) => [key, number(v)]));
}
export function buildTxIndex(transactions: BudgetTransaction[]) {
    return index({ activity: { transactions } });
}
export function buildOpeningIndex(
    accounts: OpeningAccount[] | undefined,
    firstYear: number,
    transactions: AccountTransaction[] = [],
) {
    return index({
        openings: {
            snapshot: { accounts: accounts ?? [], transactions },
            floor: period(firstYear, 1),
        },
    });
}
export function buildBudgetIndex(budgets: BudgetCell[]) {
    return new Map(budgets.map((b) => [txKey(b.year, b.month, b.categoryId), b.amount]));
}
export function firstBudgetYear(
    snapshot: {
        transactions: Array<Pick<Transaction, "date">>;
        budgets: Array<Pick<BudgetCell, "year">>;
    } | null,
    floor: number,
) {
    return (
        snapshot?.budgets.reduce(
            (y, b) => Math.min(y, b.year),
            snapshot.transactions.reduce((y, t) => Math.min(y, +t.date.slice(0, 4)), floor),
        ) ?? floor
    );
}
export function computeRange(snapshot: Snapshot, firstYear: number, lastYear: number) {
    const floor = period(firstYear, 1);
    const { months } = project(snapshot, {
        floor,
        from: floor,
        through: period(lastYear, 12),
    }).budget;
    const results = new Map<number, BudgetYearResult>();
    for (let year = firstYear; year <= lastYear; year++) {
        const rows = Array.from({ length: 12 }, (_, i) => months[period(year, i + 1)]!);
        const byCategory = new Map<Id, BudgetMonth[]>();
        const groups = new Map<Id, BudgetMonth[]>();
        const net = new Map<Id, number[]>();
        for (const id of Object.keys(rows[0]!.categories)) {
            const cells = rows.map((m) => m.categories[id]!);
            byCategory.set(
                +id,
                cells.map((c) => ({
                    budgeted: number(c.assigned),
                    outflows: number(c.outflow),
                    balance: number(c.balance),
                })),
            );
            net.set(
                +id,
                cells.map((c) => number(c.spent)),
            );
        }
        for (const id of Object.keys(rows[0]!.groups))
            groups.set(
                +id,
                rows
                    .map((m) => m.groups[id]!)
                    .map((g) => ({
                        budgeted: number(g.assigned),
                        outflows: number(g.outflow),
                        balance: number(g.positive),
                    })),
            );
        results.set(year, {
            year,
            byCategory,
            groups,
            net,
            income: rows.map((m) => number(m.inflow)),
            refunds: rows.map((m) => number(m.refunds)),
            available: rows.map((m) => number(m.available)),
            budgetedTotal: rows.map((m) => number(m.assigned)),
            cashDeficit: rows.map((m) => number(m.cash_deficit)),
            overspent: rows.map((m) => number(m.overspent)),
        });
    }
    return results;
}
export function groupTotals(result: BudgetYearResult, _categories: BudgetCategory[], id: Id) {
    return result.groups?.get(id) ?? [];
}
