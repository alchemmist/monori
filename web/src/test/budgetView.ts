import { buildSnapshot } from "./render.js";
import type { Snapshot } from "../types.js";

export function budgetFixture(): Snapshot {
    const original = buildSnapshot({
        groups: [{ id: 2, kind: "expense", name: "Living" }],
        categories: [{ id: 2, groupId: 2, name: "Groceries" }],
        budgets: [{ year: 2026, month: 1, categoryId: 2, amount: 555 }],
        transactionsTotal: 1,
    });
    const packet = Uint8Array.from(
        atob("TUZLQgEC4PoCA1JVQgEBMgEBATIBMgAAAAEBMgcyMDI2LTAxAzU1NQHw+wIAwJoMAAEBMvkBAQEy+gE="),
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
