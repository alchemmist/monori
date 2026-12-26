import { describe, expect, it } from "vitest";
import { compareTx, mergeTransactions } from "./mergeTransactions.js";
import { tx as makeTx } from "./test/render.js";
import type { Transaction } from "./types.js";

const tx = (id: number, date: string, extra: Partial<Transaction> = {}) =>
    makeTx(id, { date, ...extra });

describe("compareTx", () => {
    it("prioritizes the date even when ids run in reverse", () => {
        const earlier = tx(10, "2026-01-01");
        const later = tx(1, "2026-01-02");
        expect(compareTx(earlier, later)).toBeLessThan(0);
        expect(compareTx(later, earlier)).toBeGreaterThan(0);
    });

    it("orders by date, then by id, matching the server", () => {
        expect(compareTx(tx(1, "2026-01-01"), tx(2, "2026-01-02"))).toBe(-1);
        expect(compareTx(tx(1, "2026-01-02"), tx(2, "2026-01-01"))).toBe(1);
        // same date falls back to the id difference (a real number, not a sign)
        expect(compareTx(tx(3, "2026-01-01"), tx(7, "2026-01-01"))).toBe(-4);
        expect(compareTx(tx(7, "2026-01-01"), tx(3, "2026-01-01"))).toBe(4);
    });
});

describe("mergeTransactions", () => {
    it("keeps the canonical date, id order when an older chunk lands", () => {
        const loaded = [tx(9, "2026-03-01"), tx(10, "2026-03-02")];
        const chunk = [tx(3, "2026-01-01"), tx(4, "2026-02-01")];
        expect(mergeTransactions(loaded, chunk).map((t) => t.id)).toEqual([3, 4, 9, 10]);
    });

    it("interleaves a chunk that overlaps the loaded range", () => {
        const loaded = [tx(2, "2026-01-02"), tx(5, "2026-01-05")];
        const chunk = [tx(1, "2026-01-01"), tx(3, "2026-01-03"), tx(9, "2026-01-09")];
        expect(mergeTransactions(loaded, chunk).map((t) => t.id)).toEqual([1, 2, 3, 5, 9]);
    });

    it("breaks same-date ties by id", () => {
        const loaded = [tx(4, "2026-01-01")];
        const chunk = [tx(2, "2026-01-01"), tx(7, "2026-01-01")];
        expect(mergeTransactions(loaded, chunk).map((t) => t.id)).toEqual([2, 4, 7]);
    });

    it("keeps the loaded suffix when an incoming page ends inside the ledger", () => {
        const date = "2026-01-01";
        const loaded = [tx(1, date), tx(3, date), tx(4, date)];
        const incoming = [tx(2, date)];
        expect(mergeTransactions(loaded, incoming).map((t) => t.id)).toEqual([1, 2, 3, 4]);
    });

    it("drops duplicates and keeps the loaded copy, so optimistic edits survive", () => {
        const loaded = [tx(1, "2026-01-01", { categoryId: 42 })];
        const chunk = [tx(1, "2026-01-01", { categoryId: null })];
        const out = mergeTransactions(loaded, chunk);
        expect(out).toHaveLength(1);
        expect(out[0]!.categoryId).toBe(42);
    });

    it("returns the same array when there is nothing new", () => {
        const loaded = [tx(1, "2026-01-01")];
        expect(mergeTransactions(loaded, [])).toBe(loaded);
        expect(mergeTransactions(loaded, [tx(1, "2026-01-01")])).toBe(loaded);
    });

    it("preserves an empty ledger when an empty page arrives", () => {
        const empty: Transaction[] = [];
        expect(mergeTransactions(empty, [])).toBe(empty);
    });

    it("handles an empty ledger", () => {
        const chunk = [tx(1, "2026-01-01")];
        expect(mergeTransactions([], chunk)).toEqual(chunk);
    });
});
