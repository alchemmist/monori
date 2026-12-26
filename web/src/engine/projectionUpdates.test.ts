import { expect, it } from "vitest";
import { buildSnapshot } from "../test/render.js";
import { budgetTable, project } from "./kernel.js";
import type { Snapshot } from "../types.js";

const range = { floor: "2025-12", from: "2025-12", through: "2026-03" };
function table(state: Snapshot) {
    return budgetTable(state, range.floor, range.through);
}
function sequence(rows: number) {
    const cell = { categoryId: 2, year: 2025, month: 12, amount: 900 };
    const original = buildSnapshot({
        accounts: [{ id: 1, openingBalance: 10000, openingDate: "2025-12-01" }, { id: 2 }],
        budgets: [cell],
        transactions: [
            { id: 1, accountId: 1, date: "2025-12-29", categoryId: 2, amount: -500 },
            ...Array.from({ length: rows }, (_, i) => ({
                id: i + 10,
                accountId: 1,
                date: "2026-03-01",
                categoryId: 3,
                amount: -1,
            })),
        ],
    });
    const assign = { ...original, budgets: [{ ...cell, amount: 1100 }] };
    const edit = {
        ...assign,
        transactions: assign.transactions.map((t) => (t.id === 1 ? { ...t, amount: -700 } : t)),
    };
    const additions = buildSnapshot({
        transactions: [
            {
                id: 2,
                accountId: 1,
                date: "2025-12-31",
                amount: -300,
                transferId: "pair",
                categoryId: null,
            },
            {
                id: 3,
                accountId: 2,
                date: "2026-01-01",
                amount: 300,
                transferId: "pair",
                categoryId: null,
            },
            { id: 4, accountId: 1, date: "2026-02-01", amount: 200, refundOfId: 1 },
        ],
        transfers: [{ id: "pair", outTxId: 2, inTxId: 3 }],
    });
    const transfer = {
        ...edit,
        transactions: [...edit.transactions, ...additions.transactions.slice(0, 2)],
        transfers: additions.transfers,
    };
    const refund = {
        ...transfer,
        transactions: [...transfer.transactions, additions.transactions[2]!],
    };
    return {
        original,
        assign,
        removeAssignment: { ...assign, budgets: [] },
        restore: assign,
        edit,
        transfer,
        refund,
        removeRefund: { ...transfer, transactions: refund.transactions.filter((t) => t.id !== 4) },
        removeTransfer: {
            ...edit,
            transactions: transfer.transactions.filter((t) => t.transferId !== "pair"),
        },
        deletePurchase: { ...edit, transactions: edit.transactions.slice(1) },
        rollback: original,
    };
}

const carry = {
    original: 400,
    assign: 600,
    removeAssignment: 0,
    restore: 600,
    edit: 400,
    transfer: 400,
    refund: 600,
    removeRefund: 400,
    removeTransfer: 400,
    deletePurchase: 1100,
    rollback: 400,
} satisfies Record<keyof ReturnType<typeof sequence>, number>;

it("matches a fresh financial projection at every edit and rollback across year end", () => {
    const rows = Number(import.meta.env["VITE_MFK_ROWS"] ?? 4);
    const samples = Number(import.meta.env["VITE_MFK_SAMPLES"] ?? 0);
    expect(Number.isSafeInteger(samples) && samples >= 0).toBe(true);
    expect(Number.isSafeInteger(rows) && rows >= 0).toBe(true);
    for (let i = 0; i <= samples; i++) {
        const states = sequence(rows);
        const initial = table(states.original);
        for (const step of Object.keys(states) as (keyof typeof states)[]) {
            const state = states[step];
            const fresh = { ...state, transactions: [...state.transactions] };
            const start = performance.now();
            const actual = table(state);
            const split = performance.now();
            const expected = table(fresh);
            const end = performance.now();
            expect(actual, step).toEqual(expected);
            const effects = project(state, range);
            expect(effects, step).toEqual(project(fresh, range));
            expect(effects.budget.months["2026-02"]?.categories["2"]?.balance, step).toBe(
                String(carry[step]),
            );
            if (step === "rollback") expect(actual).toEqual(initial);
            if (i > 0)
                console.log(JSON.stringify({ step, reuse: split - start, rebuild: end - split }));
        }
    }
}, 120000);
