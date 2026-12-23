import { describe, expect, it } from "vitest";
import { categoryUsage } from "./splits.js";
import { tx } from "../test/render.js";
import type { Snapshot } from "../types.js";

// categoryUsage has two branches and neither is covered by the existing suite.
//
//   1. when the snapshot carries a precomputed `budgetView.counts`, the counts
//      are used verbatim and the transaction list is ignored;
//   2. otherwise every transaction is expanded into its effective rows (a split
//      container contributes its parts, not itself) and only rows that actually
//      carry a category id are counted — an id of 0 is a real category and must
//      count, while null must not.
describe("categoryUsage", () => {
    const withView = (counts: Record<string, number>) =>
        ({ counts }) as unknown as Snapshot["budgetView"];

    it("uses budgetView.counts verbatim instead of re-counting transactions", () => {
        const rows = [tx(1, { categoryId: 10 }), tx(2, { categoryId: 10 })];
        const usage = categoryUsage(rows, withView({ "10": 1, "20": 5 }));
        expect(usage.get(10)).toBe(1); // not 2 — the rows are ignored
        expect(usage.get(20)).toBe(5);
    });

    it("counts real rows by category when there is no budget view", () => {
        const rows = [
            tx(1, { categoryId: 10 }),
            tx(2, { categoryId: 10 }),
            tx(3, { categoryId: 11 }),
        ];
        const usage = categoryUsage(rows, undefined);
        expect([...usage.entries()].sort((a, b) => a[0] - b[0])).toEqual([
            [10, 2],
            [11, 1],
        ]);
    });

    it("treats a 0 category id as a real category and skips uncategorized rows", () => {
        const rows = [tx(1, { categoryId: 0 }), tx(2, { categoryId: null })];
        const usage = categoryUsage(rows, undefined);
        expect(usage.get(0)).toBe(1);
        expect(usage.has(0)).toBe(true);
        expect(usage.size).toBe(1); // the null row is not counted
    });
});
