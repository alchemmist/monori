import { nativeSnapshots, partialSnapshots } from "./ledger.js";
import { amounts, budgetTable, number, utility, period } from "./kernel.js";
import { reportingAccounts, type OpeningAccount } from "./reported.js";
import type { BudgetCell, Category, Id, Snapshot, Transaction } from "../types.js";

type BudgetTransaction = Pick<Transaction, "date" | "amount" | "categoryId"> &
    Partial<Pick<Transaction, "id" | "refundOfId" | "transferId" | "splits" | "baseAmount">>;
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
    baseCurrency?: string,
    rates?: Snapshot["rates"],
) {
    return index({
        openings: {
            snapshot: {
                accounts: reportingAccounts(accounts ?? [], baseCurrency, rates),
                transactions,
                baseCurrency,
            },
            floor: period(firstYear, 1),
        },
    });
}
export function buildBudgetIndex(budgets: BudgetCell[]) {
    return new Map(budgets.map((b) => [txKey(b.year, b.month, b.categoryId), b.amount]));
}
const historyYears = new WeakMap<
    Array<Pick<Transaction, "date">>,
    { first: number; last: number }
>();
export function budgetYears(
    snapshot: {
        transactions: Array<Pick<Transaction, "date">>;
        budgets: Array<Pick<BudgetCell, "year">>;
        budgetView?: Pick<NonNullable<Snapshot["budgetView"]>, "first" | "last">;
    } | null,
    floor: number,
    current: number,
) {
    if (!snapshot) return { firstYear: floor, lastYear: current };
    const { budgets } = snapshot;
    const dates = (
        nativeSnapshots.get(snapshot) ?? partialSnapshots.get(snapshot)?.ledger
    )?.bounds();
    let bounds =
        snapshot.budgetView ??
        (dates?.length === 2
            ? { first: Number(dates[0]!.slice(0, 4)), last: Number(dates[1]!.slice(0, 4)) }
            : historyYears.get(snapshot.transactions));
    if (!bounds) {
        const transactions = snapshot.transactions;
        let first = Infinity;
        let last = -Infinity;
        for (const tx of transactions) {
            const year = +tx.date.slice(0, 4);
            first = Math.min(first, year);
            last = Math.max(last, year);
        }
        bounds = { first, last };
        historyYears.set(transactions, bounds);
    }
    let firstYear = Math.min(floor, bounds.first);
    let lastYear = Math.max(floor, current, bounds.last);
    for (const { year } of budgets) {
        firstYear = Math.min(firstYear, year);
        lastYear = Math.max(lastYear, year);
    }
    return { firstYear, lastYear: lastYear + 1 };
}
export function computeRange(snapshot: Snapshot, firstYear: number, lastYear: number) {
    const table = budgetTable(snapshot, period(firstYear, 1), period(lastYear, 12));
    return readBudgetTable(table, firstYear, lastYear);
}
export function readBudgetTable(table: BigInt64Array, firstYear: number, lastYear: number) {
    let offset = 0;
    const next = () => number(table[offset++]!);
    const version = next();
    const categoryCount = next();
    const groupCount = next();
    const stride = 4 * categoryCount + 3 * groupCount + 6;
    if (
        version !== 1 ||
        categoryCount < 0 ||
        groupCount < 0 ||
        table.length !== 3 + categoryCount + groupCount + 12 * (lastYear - firstYear + 1) * stride
    )
        throw new Error("Invalid MFK budget table");
    const categories = Array.from({ length: categoryCount }, next);
    const groupIds = Array.from({ length: groupCount }, next);
    const cell = () => ({ budgeted: next(), outflows: next(), balance: next() });
    const results = new Map<number, BudgetYearResult>();
    for (let year = firstYear; year <= lastYear; year++) {
        const byCategory = new Map(categories.map((id) => [id, [] as BudgetMonth[]]));
        const groups = new Map(groupIds.map((id) => [id, [] as BudgetMonth[]]));
        const net = new Map(categories.map((id) => [id, [] as number[]]));
        const result: BudgetYearResult = {
            year,
            byCategory,
            groups,
            net,
            income: [],
            refunds: [],
            available: [],
            budgetedTotal: [],
            cashDeficit: [],
            overspent: [],
        };
        for (let i = 0; i < 12; i++) {
            for (const id of categories) {
                byCategory.get(id)!.push(cell());
                net.get(id)!.push(next());
            }
            for (const id of groupIds) groups.get(id)!.push(cell());
            result.income.push(next());
            result.refunds.push(next());
            result.available.push(next());
            result.budgetedTotal.push(next());
            result.cashDeficit.push(next());
            result.overspent.push(next());
        }
        results.set(year, result);
    }
    return results;
}
export function groupTotals(result: BudgetYearResult, _categories: BudgetCategory[], id: Id) {
    return result.groups?.get(id) ?? [];
}
