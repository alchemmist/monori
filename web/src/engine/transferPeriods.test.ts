import { expect, it } from "vitest";
import { buildSnapshot } from "../test/render.js";
import { accountBalances, monthlySeries } from "./analytics.js";
import { computeRange } from "./budget.js";

it("posts a transfer on bank dates without consuming budget across months", () => {
    const debit = {
        id: 1,
        accountId: 1,
        categoryId: null,
        transferId: "pair",
        date: "2026-01-31",
        amount: -5_000_000,
    };
    const credit = { ...debit, id: 2, accountId: 2, date: "2026-02-01", amount: 5_000_000 };
    const data = buildSnapshot({
        accounts: [
            { id: 1, name: "Card", openingBalance: 10_000_000, openingDate: "2026-01-01" },
            { id: 2, name: "Cash", openingBalance: 0 },
        ],
        transactions: [debit, credit],
        groups: [],
        categories: [],
        budgets: [],
    });
    expect([
        ...accountBalances({
            ...data,
            transactions: data.transactions.filter((t) => t.date < "2026-02-01"),
        }).values(),
    ]).toEqual([5_000_000, 0]);
    expect([...accountBalances(data).values()]).toEqual([5_000_000, 5_000_000]);
    expect(computeRange(data, 2026, 2026).get(2026)?.available.slice(0, 2)).toEqual([
        10_000_000, 10_000_000,
    ]);
    expect(monthlySeries(data)).toEqual([]);
});
