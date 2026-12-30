import { sessionToken } from "../demo/session.js";
import { api } from "../api.js";
import type { BudgetContext } from "./context.js";
import type { BudgetCell, Id } from "../types.js";
import { SessionChangedError } from "./context.js";
import { withBudgets } from "../engine/ledger.js";
import { epochs } from "./epochs.js";
export interface BudgetActions {
    setBudget: (categoryId: Id, year: number, month: number, amount: number) => Promise<void>;
    fillBudgetForward: (categoryId: Id, year: number, month: number) => Promise<number>;
    setBudgets: (cells: BudgetCell[]) => Promise<void>;
    copyBudgetYear: (fromYear: number, toYear: number) => Promise<number>;
}
let nextBudgetRevision = 0;
const budgetRevisions = new Map<string, number>();
const failedBudgetWrites = new Map<string, unknown>();
let budgetBaselines = new Map<string, BudgetCell | undefined>();

export function resetBudgetWrites() {
    nextBudgetRevision = 0;
    budgetRevisions.clear();
    failedBudgetWrites.clear();
    budgetBaselines = new Map();
}
function budgetKey(categoryId: Id, year: number, month: number) {
    return `${year}:${categoryId}:${month}`;
}

export function createBudgetActions({
    get,
    set,
    isDemo,
    requireSnapshot,
    sessionStamp,
    assertCurrentSession,
    chainedBudgetOperation,
}: BudgetContext): BudgetActions {
    return {
        /** Optimistic budget edit: local state changes instantly, server call follows. */
        setBudget(categoryId, year, month, amount) {
            const stamp = sessionStamp();
            const key = budgetKey(categoryId, year, month);
            const revision = ++nextBudgetRevision;
            budgetRevisions.set(key, revision);
            const snapshot = requireSnapshot(get().snapshot);
            const before = snapshot.budgets.find(
                (b) => b.categoryId === categoryId && b.year === year && b.month === month,
            );
            if (!budgetBaselines.has(key)) budgetBaselines.set(key, before);
            const budgets = snapshot.budgets.filter(
                (b) => !(b.categoryId === categoryId && b.year === year && b.month === month),
            );
            if (amount !== 0) budgets.push({ categoryId, year, month, amount });
            set({ snapshot: withBudgets(snapshot, budgets) });
            if (isDemo()) return Promise.resolve();
            const write = chainedBudgetOperation(stamp, async () => {
                try {
                    await api.putBudget({
                        categoryId,
                        year,
                        month,
                        amount,
                        expectedAmount: budgetBaselines.get(key)?.amount ?? 0,
                    });
                    assertCurrentSession(stamp);
                    failedBudgetWrites.delete(key);
                    budgetBaselines.set(
                        key,
                        amount === 0 ? undefined : { categoryId, year, month, amount },
                    );
                } catch (error) {
                    if (stamp.token === sessionToken()) {
                        failedBudgetWrites.set(key, error);
                        if (budgetRevisions.get(key) === revision) {
                            const current = requireSnapshot(get().snapshot);
                            const restored = current.budgets.filter(
                                (b) =>
                                    !(
                                        b.categoryId === categoryId &&
                                        b.year === year &&
                                        b.month === month
                                    ),
                            );
                            const baseline = budgetBaselines.get(key);
                            if (baseline) restored.push(baseline);
                            set({ snapshot: withBudgets(current, restored) });
                        }
                    }
                    throw error;
                }
            });
            write.catch((e) => {
                if (
                    !(e instanceof SessionChangedError) &&
                    stamp.epoch === epochs.session &&
                    stamp.token === sessionToken()
                ) {
                    set({
                        toast: {
                            title: "Failed to save budget",
                            theme: "danger",
                            content: String(e),
                        },
                    });
                }
            });
            void write
                .finally(() => {
                    if (stamp.epoch === epochs.session && budgetRevisions.get(key) === revision) {
                        budgetBaselines.delete(key);
                    }
                })
                .catch(() => undefined);
            return write;
        },

        /** Copy one category's current month into every later month of the year.
         * Unlike a display-only fill, this is one bulk request, so the resulting
         * plan is persisted atomically before the grid updates. */
        async fillBudgetForward(categoryId, year, month) {
            const snapshot = requireSnapshot(get().snapshot);
            const amount =
                snapshot.budgets.find(
                    (b) => b.categoryId === categoryId && b.year === year && b.month === month,
                )?.amount ?? 0;
            const cells = Array.from({ length: 12 - month }, (_, i) => ({
                categoryId,
                year,
                month: month + i + 1,
                amount,
            }));
            if (!cells.length) return 0;
            await get().setBudgets(cells);
            return cells.length;
        },

        /** Persist an explicit set of ordinary budget cells atomically. */
        async setBudgets(cells) {
            if (!cells.length) return;
            const stamp = sessionStamp();
            const revision = nextBudgetRevision;
            const current = requireSnapshot(get().snapshot);
            const key = (cell: BudgetCell) => budgetKey(cell.categoryId, cell.year, cell.month);
            const expected = new Map(current.budgets.map((b) => [key(b), b.amount]));
            const edits = cells.map((cell) => ({
                ...cell,
                expectedAmount: expected.get(key(cell)) ?? 0,
            }));
            const apply = () => {
                const snapshot = requireSnapshot(get().snapshot);
                const keys = new Set(cells.map(key));
                const budgets = snapshot.budgets.filter((b) => !keys.has(key(b)));
                for (const cell of cells) {
                    if ((budgetRevisions.get(key(cell)) ?? 0) > revision) {
                        const optimistic = snapshot.budgets.find((b) => key(b) === key(cell));
                        if (optimistic) budgets.push(optimistic);
                        budgetBaselines.set(key(cell), cell.amount === 0 ? undefined : cell);
                    } else if (cell.amount !== 0) budgets.push(cell);
                }
                set({ snapshot: withBudgets(snapshot, budgets) });
            };
            if (isDemo()) return apply();
            await chainedBudgetOperation(stamp, async () => {
                await api.bulkBudgets(edits);
                assertCurrentSession(stamp);
                for (const cell of cells) failedBudgetWrites.delete(key(cell));
                apply();
            });
        },

        copyBudgetYear(fromYear, toYear) {
            const stamp = sessionStamp();
            const revision = nextBudgetRevision;
            return chainedBudgetOperation(stamp, async () => {
                const failedWrite = failedBudgetWrites.values().next();
                if (failedWrite.done === false) throw failedWrite.value;

                let copied: number;
                let targetBudgets: BudgetCell[];
                if (isDemo()) {
                    targetBudgets = requireSnapshot(get().snapshot)
                        .budgets.filter((b) => b.year === fromYear)
                        .map((b) => ({ ...b, year: toYear }));
                    copied = targetBudgets.length;
                } else {
                    const response = await api.copyBudgetYear(fromYear, toYear);
                    copied = response.copied;
                    targetBudgets = response.budgets;
                }

                const copiedCells = new Map(
                    targetBudgets.map((b) => [budgetKey(b.categoryId, b.year, b.month), b]),
                );
                for (const [key, version] of budgetRevisions) {
                    if (version > revision && key.startsWith(`${toYear}:`)) {
                        budgetBaselines.set(key, copiedCells.get(key));
                    }
                }
                const changedAfterRequest = (b: BudgetCell) =>
                    (budgetRevisions.get(budgetKey(b.categoryId, b.year, b.month)) ?? 0) > revision;
                const snapshot = requireSnapshot(get().snapshot);
                const budgets = snapshot.budgets.filter(
                    (b) => b.year !== toYear || changedAfterRequest(b),
                );
                budgets.push(...targetBudgets.filter((b) => !changedAfterRequest(b)));
                set({ snapshot: withBudgets(snapshot, budgets) });
                return copied;
            });
        },
    };
}
