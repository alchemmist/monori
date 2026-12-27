import { describe, expect, it } from "vitest";
import { transactionCsv } from "./transactionCsv.js";
import { tx as makeTx } from "../test/render.js";
import type { Transaction } from "../types.js";

const tx = (id: number, extra: Partial<Transaction> = {}) => makeTx(id, extra);
const accounts = new Map([
    [1, { name: "Checking" }],
    [2, { name: 'Savings, "primary"' }],
]);
const categories = new Map([
    [10, { name: "Groceries" }],
    [11, { name: "Rent" }],
]);

describe("transactionCsv", () => {
    it("emits the header and one CRLF-terminated row per transaction", () => {
        const out = transactionCsv([tx(1, { accountId: 1, categoryId: 10 })], accounts, categories);
        expect(out.split("\r\n")[0]).toBe(
            "Date,Description,Amount,Bank category,Account,Category,Comment",
        );
        expect(out.split("\r\n")).toHaveLength(2);
    });

    it("renders dates, amounts and resolved names", () => {
        const out = transactionCsv(
            [
                tx(1, {
                    date: "2026-02-03T14:00:00Z",
                    description: "Tea",
                    amount: -12345,
                    accountId: 1,
                    categoryId: 10,
                }),
            ],
            accounts,
            categories,
        );
        expect(out.split("\r\n")[1]).toBe("2026-02-03,Tea,-123.45,,Checking,Groceries,");
        expect(out.split("\r\n")[1]!.split(",")).toHaveLength(7);
    });

    it("neutralizes formula and control-character payloads with a leading apostrophe", () => {
        const rows = transactionCsv(
            [
                tx(1, { description: "=SUM(A1:A9)", accountId: 1 }),
                tx(2, { description: "+cmd", accountId: 1 }),
                tx(3, { description: "@ping", accountId: 1 }),
                tx(4, { description: "-1+1", accountId: 1 }),
                tx(5, { description: "\t Tab", accountId: 1 }),
            ],
            accounts,
            categories,
        ).split("\r\n");
        expect(rows[1]!.split(",")[1]).toBe("'=SUM(A1:A9)");
        expect(rows[2]!.split(",")[1]).toBe("'+cmd");
        expect(rows[3]!.split(",")[1]).toBe("'@ping");
        expect(rows[4]!.split(",")[1]).toBe("'-1+1");
        expect(rows[5]!.split(",")[1]).toBe("'\t Tab");
    });

    it("leaves harmless values untouched", () => {
        const out = transactionCsv(
            [tx(1, { description: "Coffee #2", bankCategory: "food", comment: "ok" })],
            accounts,
            categories,
        );
        expect(out.split("\r\n")[1]).toContain("Coffee #2");
        expect(out.split("\r\n")[1]).toContain("food");
        expect(out.split("\r\n")[1]).toContain("ok");
    });

    it("quotes commas, newlines and double quotes exactly once", () => {
        const out = transactionCsv(
            [tx(1, { description: 'a,b\nc "q"', accountId: 2, categoryId: 11 })],
            accounts,
            categories,
        );
        const row = out.split("\r\n")[1]!;
        expect(row).toContain('"a,b\nc ""q"""');
        expect(row).toContain('"Savings, ""primary"""');
        expect(row).toContain(",Rent,");
    });

    it("falls back to the whole-transaction category when splits are present but empty", () => {
        const out = transactionCsv([tx(1, { splits: [], categoryId: 11 })], accounts, categories);
        expect(out.split("\r\n")[1]).toContain(",Rent,");
        expect(out.split("\r\n")[1]).not.toContain("undefined");
    });

    it("joins split categories and tolerates missing lookups", () => {
        const out = transactionCsv(
            [
                tx(1, {
                    accountId: 99,
                    splits: [
                        { partId: "a", categoryId: 10, amount: 1, description: "x" },
                        { partId: "b", categoryId: 77, amount: 2, description: "y" },
                    ],
                }),
                tx(2, { categoryId: null }),
            ],
            accounts,
            categories,
        );
        const rows = out.split("\r\n");
        expect(rows[1]).toContain("Groceries; ");
        expect(rows[1]).toContain(",");
        expect(rows[1]).not.toContain("77");
        expect(rows[2]).toMatch(/,,\r?$/);
        expect(rows[2]).not.toMatch(/Groceries|Rent/);
    });
});
