import { describe, expect, it } from "vitest";
import { categoryUsage } from "./splits.js";
import { buildSnapshot, tx } from "../test/render.js";
import type { Snapshot } from "../types.js";

const view = (counts: Record<string, number>): Snapshot =>
    ({ budgetView: { counts } }) as unknown as Snapshot;

describe("categoryUsage", () => {
    it("uses budgetView.counts verbatim instead of re-counting transactions", () => {
        const snapshot = view({ 10: 1, 20: 5 });
        snapshot.transactions = [tx(1, { categoryId: 10 }), tx(2, { categoryId: 10 })];
        const usage = categoryUsage(snapshot);
        expect(usage.get(10)).toBe(1);
        expect(usage.get(20)).toBe(5);
    });

    it("counts effective rows by category when there is no budget view", () => {
        const snapshot = buildSnapshot({
            transactions: [
                tx(1, { categoryId: 10 }),
                tx(2, { categoryId: 10 }),
                tx(3, { categoryId: 11 }),
            ],
        });
        const usage = categoryUsage(snapshot);
        expect([...usage.entries()].sort((a, b) => a[0] - b[0])).toEqual([
            [10, 2],
            [11, 1],
        ]);
    });

    it("counts the empty list as no usage", () => {
        expect(categoryUsage(buildSnapshot()).size).toBe(0);
    });

    it("treats a 0 category id as a real category and skips uncategorized rows", () => {
        const snapshot = buildSnapshot({
            transactions: [tx(1, { categoryId: 0 }), tx(2, { categoryId: null })],
        });
        const usage = categoryUsage(snapshot);
        expect(usage.get(0)).toBe(1);
        expect(usage.has(0)).toBe(true);
        expect(usage.size).toBe(1);
    });
});
