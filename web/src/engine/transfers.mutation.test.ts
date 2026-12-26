import { describe, expect, it } from "vitest";
import { mergeTransferRows, type TransferTableItem } from "./transfers.js";
import type { Transaction } from "../types.js";

const tx = (
    id: number,
    amount: number,
    accountId: number,
    transferId: string | null = null,
    date = "2026-03-10",
): Transaction => ({
    id,
    date: `${date}T12:00:00`,
    amount,
    description: "Transfer",
    bankCategory: "",
    categoryId: null,
    accountId,
    transferId,
    comment: "",
});

const only = (items: TransferTableItem[]) => {
    if (items.length !== 1) throw new Error(`expected a single row, got ${items.length}`);
    return items[0]!;
};

// mergeTransferRows picks the legs of a transfer by a strict sign: the outgoing
// leg is the one whose amount is strictly below zero and the incoming leg is the
// one strictly above zero. A `<=` / `>=` mutant would silently grab a zero-valued
// leg as a transfer side. A real ledger never carries a 0-amount transfer leg, so
// the guard's job is to refuse to collapse such a malformed pair into a transfer
// row at all and leave it as ordinary transactions.
describe("mergeTransferRows leg sign guard", () => {
    it("refuses to merge a transfer pair that has no strictly-negative leg", () => {
        const zero = tx(1, 0, 1, "x");
        const pos = tx(2, 500, 2, "x");
        const items = mergeTransferRows([zero, pos]);
        expect(items.every((i) => i.kind === "tx")).toBe(true);
        expect(items.map((i) => (i.kind === "tx" ? i.tx.id : null))).toEqual([1, 2]);
    });

    it("refuses to merge a transfer pair that has no strictly-positive leg", () => {
        const neg = tx(1, -500, 1, "x");
        const zero = tx(2, 0, 2, "x");
        const items = mergeTransferRows([neg, zero]);
        expect(items.every((i) => i.kind === "tx")).toBe(true);
        expect(items.map((i) => (i.kind === "tx" ? i.tx.id : null))).toEqual([1, 2]);
    });

    it("still merges a normal negative/positive pair into one transfer row", () => {
        const items = mergeTransferRows([tx(1, -500, 1, "x"), tx(2, 500, 2, "x")]);
        const row = only(items);
        expect(row.kind).toBe("transfer");
        if (row.kind === "transfer") expect(row.amount).toBe(500);
    });
});
