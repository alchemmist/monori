import { buildSnapshot } from "./render.js";
import { computeRange } from "../engine/budget.js";
import type { Snapshot } from "../types.js";

export function budgetBootstrapFixture(year = new Date().getFullYear()): Snapshot {
    const snapshot = budgetFixture();
    const view = snapshot.budgetView!;
    const results = computeRange(snapshot, view.start, year);
    view.initial = { year, results: new Map([...results].filter(([key]) => key >= year - 1)) };
    return snapshot;
}

export function budgetFixture(): Snapshot {
    const original = buildSnapshot({
        groups: [{ id: 2, kind: "expense", name: "Living" }],
        categories: [{ id: 2, groupId: 2, name: "Groceries" }],
        budgets: [{ year: 2026, month: 1, categoryId: 2, amount: 555 }],
        transactionsTotal: 1,
    });
    const packet = Uint8Array.from(
        atob("TUZLQgID4PoCA1JVQgEBMgEBATIBMgAAAAEBMgcyMDI2LTAxAzU1NQHw+wIAwJoMAAABATL5AQEBMvoB"),
        (c) => c.charCodeAt(0),
    );
    return {
        ...original,
        budgetView: {
            original,
            packet,
            counts: { 2: 1 },
            floor: 2020,
            start: 2020,
            first: 2020,
            last: 2026,
        },
    };
}
