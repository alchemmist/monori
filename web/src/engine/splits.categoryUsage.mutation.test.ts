import { describe, expect, it } from "vitest";
import { categoryUsage } from "./splits.js";
import { tx } from "../test/render.js";
import type { Snapshot } from "../types.js";

// main turned categoryUsage from (transactions, budgetView) into (snapshot: Snapshot), and
// CI builds the merge, so a call written for one signature does not compile against the
// other. Binding the export through a rest parameter keeps this file valid on the base, on
// main and on the merge: the two-parameter signature reads the pair positionally, and
// main's single-snapshot signature destructures the same two values from the object that
// carries both. The fixture is a plain object, never registered in nativeSnapshots, so the
// JavaScript branches under test are the ones that run.
type Usage = Map<number, number>;
const binding = categoryUsage as unknown as (...args: unknown[]) => Usage;
const call_usage = (
    transactions: ReturnType<typeof tx>[],
    budgetView?: Snapshot["budgetView"],
): Usage =>
    categoryUsage.length >= 2
        ? binding(transactions, budgetView)
        : binding({ transactions, budgetView });

describe("categoryUsage", () => {
    it("uses budgetView.counts verbatim instead of re-counting transactions", () => {
        const usage = call_usage(
            [tx(1, { categoryId: 10 }), tx(2, { categoryId: 10 })],
            // Only the counts field is read on the path under test; the native framing fields
            // of BudgetView belong to the wasm path this fixture deliberately does not take.
            { counts: { 10: 1, 20: 5 } } as unknown as Snapshot["budgetView"],
        );
        expect(usage.get(10)).toBe(1);
        expect(usage.get(20)).toBe(5);
    });

    it("counts effective rows by category when there is no budget view", () => {
        const usage = call_usage([
            tx(1, { categoryId: 10 }),
            tx(2, { categoryId: 10 }),
            tx(3, { categoryId: 11 }),
        ]);
        expect([...usage.entries()].sort((a, b) => a[0] - b[0])).toEqual([
            [10, 2],
            [11, 1],
        ]);
    });

    it("counts the empty list as no usage", () => {
        expect(call_usage([]).size).toBe(0);
    });

    it("treats a 0 category id as a real category and skips uncategorized rows", () => {
        const usage = call_usage([tx(1, { categoryId: 0 }), tx(2, { categoryId: null })]);
        expect(usage.get(0)).toBe(1);
        expect(usage.has(0)).toBe(true);
        expect(usage.size).toBe(1);
    });
});
