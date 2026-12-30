import { amounts, number, period, utility } from "./kernel.js";
import type { Account, BudgetCell, Id, Transaction } from "../types.js";

/**
 * Test-only adapters over the Rust kernel's `amounts` utility, plus the key
 * formats it indexes by. Production budget math goes through `computeRange`
 * (the `budgetTable` kernel call); this module exists so tests can ask the
 * kernel for an activity/openings index directly.
 */
type BudgetTransaction = Pick<Transaction, "date" | "amount" | "categoryId"> &
    Partial<Pick<Transaction, "id" | "refundOfId" | "transferId" | "splits">>;
type OpeningAccount = Pick<Account, "id" | "openingBalance"> &
    Partial<Pick<Account, "openingDate" | "offBudget">>;
type AccountTransaction = Pick<Transaction, "accountId" | "date">;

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
