import { expect, it } from "vitest";
import { buildSnapshot } from "../test/render.js";
import { computeRange } from "./budget.js";
import { quickBudget } from "./quickBudget.js";

it("copies December into January, including clears, but never substitutes zero for missing history", () => {
    const snapshot = buildSnapshot({
        budgets: [
            { categoryId: 2, year: 2025, month: 12, amount: 125 },
            { categoryId: 3, year: 2026, month: 1, amount: 250 },
        ],
    });
    const range = computeRange(snapshot, 2025, 2026);
    const { last } = quickBudget(snapshot, range, 2026, 1);
    expect(last.cells).toEqual([
        { categoryId: 2, year: 2026, month: 1, amount: 125 },
        { categoryId: 3, year: 2026, month: 1, amount: 0 },
    ]);
    expect(last.available).toBe(99750);
    range.get(2025)!.byCategory.delete(3);
    expect(quickBudget(snapshot, range, 2026, 1).last.cells).toEqual([]);
    range.delete(2025);
    expect(quickBudget(snapshot, range, 2026, 1).last.unavailable).toBeTruthy();
    range.get(2026)!.byCategory.delete(3);
    expect(quickBudget(snapshot, range, 2026, 1).cover.unavailable).toBe("Missing budget history");
});

it("averages three complete prior months, including zero and reducing spending for linked refunds", () => {
    const snapshot = buildSnapshot({
        budgets: [
            { categoryId: 2, year: 2025, month: 10, amount: 999 },
            { categoryId: 2, year: 2025, month: 11, amount: 247 },
            { categoryId: 2, year: 2026, month: 1, amount: 52 },
            { categoryId: 2, year: 2026, month: 2, amount: 123 },
        ],
        transactions: [
            { id: 1, date: "2025-12-10", amount: -320 },
            { id: 2, date: "2026-02-01", amount: 100, refundOfId: 1 },
            { id: 3, date: "2026-02-05", amount: -400 },
        ],
    });
    const range = computeRange(snapshot, 2025, 2026);
    const plans = quickBudget(snapshot, range, 2026, 2);
    expect(plans.assigned.cells).toEqual([{ categoryId: 2, year: 2026, month: 2, amount: 100 }]);
    expect(plans.spent.cells).toEqual([{ categoryId: 2, year: 2026, month: 2, amount: 73 }]);
    range.delete(2025);
    const partial = quickBudget(snapshot, range, 2026, 2);
    expect(partial.assigned.unavailable).toBeTruthy();
    expect(partial.spent.unavailable).toBeTruthy();
    expect(partial.last.cells[0]?.amount).toBe(52);
});

it("covers only the remaining deficit and funds targets through the selected month without double counting", () => {
    const snapshot = buildSnapshot({
        groups: [
            { id: 1, kind: "income" },
            { id: 2, kind: "expense" },
            { id: 3, kind: "goal" },
        ],
        categories: [
            { id: 1, groupId: 1 },
            { id: 2, groupId: 2 },
            { id: 3, groupId: 3, goalTarget: 10000 },
            { id: 4, groupId: 3, goalTarget: 15000, archived: true },
            { id: 5, groupId: 3, goalTarget: 100 },
            { id: 6, groupId: 3 },
        ],
        budgets: [
            { categoryId: 2, month: 1, amount: 800 },
            { categoryId: 2, month: 2, amount: 100 },
            { categoryId: 3, year: 2025, month: 12, amount: 3000 },
            { categoryId: 3, month: 2, amount: 1200 },
            { categoryId: 3, month: 3, amount: 7000 },
            { categoryId: 5, month: 1, amount: 200 },
            { categoryId: 6, month: 1, amount: -100 },
        ],
        transactions: [
            { date: "2026-02-01", amount: -901, categoryId: 2 },
            { date: "2026-02-02", amount: -4300, categoryId: 3 },
        ],
    });
    const range = computeRange(snapshot, 2025, 2026);
    const plans = quickBudget(snapshot, range, 2026, 2);
    const grocery = { categoryId: 2, year: 2026, month: 2, amount: 101 };
    const goal = { categoryId: 3, year: 2026, month: 2, amount: 7000 };
    expect(plans.cover.cells).toEqual([grocery, { ...goal, amount: 1300 }]);
    expect(plans.target.cells).toEqual([goal]);
    expect(plans.underfunded.cells).toEqual([grocery, goal]);
    expect(plans.group(2).underfunded.cells).toEqual([grocery]);
    expect(plans.byCategory.has(1)).toBe(false);
    expect(plans.byCategory.has(4)).toBe(false);
    expect(plans.byCategory.get(3)?.target.cells).toEqual([goal]);
});

it("disables a fill that would take available outside safe integer kopecks", () => {
    const snapshot = buildSnapshot({
        accounts: [{ openingBalance: Number.MAX_SAFE_INTEGER, openingDate: "2026-01-01" }],
        budgets: [
            { categoryId: 2, month: 1, amount: 100 },
            { categoryId: 2, month: 2, amount: -100 },
        ],
    });
    const plans = quickBudget(snapshot, computeRange(snapshot, 2026, 2026), 2026, 3);
    expect(plans.last.unavailable).toBe("Amount out of range");
    expect(plans.last.cells).toEqual([]);
    expect(plans.last.available).toBeNull();
});

it("rejects the entire target fill when a prior deallocation makes one assignment unsafe", () => {
    const snapshot = buildSnapshot({
        groups: [{ id: 3, kind: "goal" }],
        categories: [
            { id: 4, groupId: 3, goalTarget: 125 },
            { id: 5, groupId: 3, goalTarget: Number.MAX_SAFE_INTEGER },
        ],
        budgets: [{ categoryId: 5, month: 1, amount: -1 }],
    });
    const plans = quickBudget(snapshot, computeRange(snapshot, 2026, 2026), 2026, 2);
    expect(plans.target.unavailable).toBe("Amount out of range");
    expect(plans.target.cells).toEqual([]);
    expect(plans.underfunded.cells).toEqual([]);
});

it("rounds one and two thirds of a kopeck to the nearest integer for assignments and spending", () => {
    const snapshot = buildSnapshot({
        budgets: [
            { categoryId: 2, month: 1, amount: -1 },
            { categoryId: 3, month: 1, amount: -2 },
            { categoryId: 2, month: 4, amount: 10 },
        ],
        transactions: [
            { categoryId: 2, date: "2026-02-01", amount: -1 },
            { categoryId: 3, date: "2026-02-01", amount: -2 },
        ],
    });
    const plans = quickBudget(snapshot, computeRange(snapshot, 2026, 2026), 2026, 4);
    expect(plans.assigned.cells.map((cell) => cell.amount)).toEqual([0, -1]);
    expect(plans.spent.cells.map((cell) => cell.amount)).toEqual([0, 1]);
});

it("adds the larger balance deficit once even when the goal already has an assignment", () => {
    const snapshot = buildSnapshot({
        groups: [{ id: 3, kind: "goal" }],
        categories: [{ id: 4, groupId: 3, goalTarget: 500 }],
        budgets: [{ categoryId: 4, month: 1, amount: 400 }],
        transactions: [{ categoryId: 4, date: "2026-01-05", amount: -750 }],
    });
    const plans = quickBudget(snapshot, computeRange(snapshot, 2026, 2026), 2026, 1);
    expect(plans.target.cells[0]?.amount).toBe(500);
    expect(plans.underfunded.cells).toEqual([{ categoryId: 4, year: 2026, month: 1, amount: 750 }]);
});

it("disables fills without a selected year or its available amount", () => {
    const snapshot = buildSnapshot();
    const range = computeRange(snapshot, 2026, 2026);
    expect(quickBudget(snapshot, range, 2027, 1).last.unavailable).toBe("Missing budget history");
    range.get(2026)!.available.pop();
    expect(quickBudget(snapshot, range, 2026, 12).cover).toEqual({
        cells: [],
        available: null,
        unavailable: "Missing budget history",
    });
});

it("rejects a negative available preview below the safe kopeck limit", () => {
    const snapshot = buildSnapshot({
        accounts: [{ openingBalance: Number.MIN_SAFE_INTEGER + 1, openingDate: "2026-01-01" }],
        budgets: [{ categoryId: 2, month: 2, amount: 1 }],
    });
    const plans = quickBudget(snapshot, computeRange(snapshot, 2026, 2026), 2026, 3);
    expect(plans.last.unavailable).toBe("Amount out of range");
    expect(plans.last.available).toBeNull();
});
