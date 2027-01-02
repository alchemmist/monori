import { nativeSnapshot, scopedReport } from "./ledger.js";
import { durations } from "../loadTrace.js";
import { budgetFixture } from "../test/budgetView.js";
import { expect, it, vi } from "vitest";
import { BudgetBasis, Ledger, Session } from "../../mfk/mfk_wasm.js";
import { z } from "zod";
import { computeRange } from "./budget.js";
import { buildSnapshot } from "../test/render.js";
import { reserveRefunds } from "./refunds.js";
import {
    dashboard,
    budgetTable,
    amounts,
    number,
    decimalMinor,
    economicReport,
    project,
    utility,
} from "./kernel.js";

it("rejects unsafe inputs and surfaces kernel diagnostics", () => {
    expect(() => utility(z.string(), { decimal: 2 ** 53 })).toThrow("safe integers");
    expect(() => utility(z.string(), { decimal: "1.234" })).toThrow("invalid_amount");
});

it("validates canonical amounts and rejects unsafe results before rendering", () => {
    for (const invalid of ["+1", "-0", "01", "-01", "1.0", " 1", "1 ", "x0", "0x", "1x", "x1", ""])
        expect(amounts.safeParse({ value: invalid }).success).toBe(false);
    expect(amounts.parse({ zero: "0", negative: "-1", positive: "123" })).toEqual({
        zero: "0",
        negative: "-1",
        positive: "123",
    });
    expect(() => number("9007199254740992")).toThrow(RangeError);
    expect(decimalMinor("1.234")).toBeNull();
    expect(decimalMinor("90071992547409.92")).toBeNull();
    expect(decimalMinor("90071992547409.91")).toBe(Number.MAX_SAFE_INTEGER);
});

it("reuses the same report only for the same floor and projection", () => {
    const ledger = buildSnapshot({
        transactions: [
            { id: 1, date: "2026-03-01", categoryId: 2, amount: -500 },
            { id: 2, date: "2026-01-01", categoryId: 2, amount: -400 },
            { id: 3, date: "2026-02-01", categoryId: 2, amount: -200 },
        ],
    });
    const full = project(ledger);
    expect(Object.keys(full.budget.months)).toEqual(["2026-01", "2026-02", "2026-03"]);
    expect(project(ledger)).toBe(full);
    expect(economicReport(ledger)).toEqual(full.analytics);
    expect(economicReport(ledger)).toBe(economicReport(ledger));
    expect(Object.keys(project(ledger, { from: "2026-02" }).budget.months)).toEqual(["2026-02"]);
    expect(project(ledger, { floor: "2026-01" })).not.toBe(full);
    expect(project(ledger, { from: "2026-02" }).budget.months).toHaveProperty("2026-02");
});

it("reserves an unlinked purchase once its full amount is requested", () => {
    const { transactions } = buildSnapshot({ transactions: [{ id: 1, amount: -100 }] });
    expect(
        reserveRefunds(transactions, [
            [100, [1]],
            [1, [1]],
        ]).targets,
    ).toEqual([1, null]);
});

it("does not double-book a purchase with an unknown refund amount", () => {
    const { transactions } = buildSnapshot({
        transactions: [{ id: 1, amount: -100, refundIds: [2] }],
    });
    expect(reserveRefunds(transactions, [[100, [1]]]).targets).toEqual([null]);
});

it("reserves hidden credits once and keeps two independent loaded credits", () => {
    const { transactions } = buildSnapshot({
        transactions: [
            { id: 1, amount: -100, refundIds: [2, 4], refundAmounts: { 2: 20, 4: 30 } },
            { id: 2, amount: 20, refundOfId: 1 },
            { id: 3, amount: 10, refundOfId: 1 },
            { id: 5, amount: -50, refundIds: [6], refundAmounts: { 6: 15 } },
        ],
    });
    expect(
        reserveRefunds(transactions, [
            [41, [1]],
            [40, [1]],
        ]),
    ).toEqual({ targets: [null, 1], totals: { 1: 60, 5: 15 } });
});

it("rejects malformed decimals and includes the precise diagnostic location", () => {
    expect(decimalMinor("2.675")).toBeNull();
    expect(() => utility(z.string(), { decimal: "2.675" })).toThrow("MFK invalid_amount: decimal");
});

it("infers bounds with an explicit end and with no transactions", () => {
    const ledger = buildSnapshot({
        transactions: [
            { date: "2026-01-01", categoryId: 2, amount: -1 },
            { date: "2026-03-01", categoryId: 2, amount: -1 },
        ],
    });
    expect(Object.keys(project(ledger, { through: "2026-02" }).budget.months)).toEqual([
        "2026-01",
        "2026-02",
    ]);
    expect(Object.keys(project(buildSnapshot(), { floor: "2026-04" }).budget.months)).toEqual([
        "2026-04",
    ]);
});

it("includes linked totals without reverse metadata or pending requests", () => {
    const { transactions } = buildSnapshot({
        transactions: [
            { id: 1, amount: -100 },
            { id: 2, amount: 10, refundOfId: 1 },
        ],
    });
    expect(reserveRefunds(transactions, [])).toEqual({ targets: [], totals: { 1: 10 } });
});

it("keeps explicit query windows separate from cached ledger bounds after a store replacement", () => {
    const original = buildSnapshot({
        transactions: [
            { id: 1, date: "2026-02-01", amount: -50, categoryId: 2 },
            { id: 2, date: "2026-04-01", amount: -10, categoryId: 2 },
        ],
    });
    const clipped = { through: "2026-03" };
    expect(Object.keys(project(original, clipped).budget.months)).toEqual(["2026-02", "2026-03"]);
    expect(Object.keys(project(original).budget.months)).toEqual(["2026-02", "2026-03", "2026-04"]);
    const next = {
        ...original,
        transactions: [
            ...original.transactions,
            { ...original.transactions[0]!, id: 3, date: "2026-01-31" },
        ],
    };
    expect(Object.keys(project(next, clipped).budget.months)).toEqual([
        "2026-01",
        "2026-02",
        "2026-03",
    ]);
    expect(Object.keys(project(original, clipped).budget.months)).toEqual(["2026-02", "2026-03"]);
});

it("does not propagate a nested credit or count a reverse link twice", () => {
    const { transactions } = buildSnapshot({
        transactions: [
            { id: 1, amount: -100, refundIds: [2], refundAmounts: { 2: 99 } },
            { id: 2, amount: 20, refundOfId: 1, refundIds: [3] },
            { id: 3, amount: 5, refundOfId: 2 },
        ],
    });
    expect(reserveRefunds(transactions, [[80, [2, 1]]])).toEqual({
        targets: [1],
        totals: { 1: 20, 2: 5 },
    });
});

it("reuses ledger facts for budget edits and matches full projections after replacements", () => {
    const source = buildSnapshot({
        transactions: [{ id: 1, date: "2026-01-03", categoryId: 2, amount: -500 }],
    });
    const floor = "2026-01";
    const through = "2026-12";
    const months = (snapshot: typeof source) => budgetTable(snapshot, floor, through);
    const initial = months(source);
    expect(months({ ...source })).toBe(initial);
    const cell = { year: 2026, month: 1, categoryId: 2, amount: 900 };
    const edit = { ...source, budgets: [cell] };
    expect(computeRange(edit, 2026, 2026).get(2026)!.byCategory.get(2)![0]!.balance).toBe(400);
    expect(() => months({ ...source, budgets: [cell, cell] })).toThrow("duplicate_assignment");
    expect(months(source)).toEqual(initial);
    for (const snapshot of [
        edit,
        { ...edit, accounts: edit.accounts.map((a) => ({ ...a, openingBalance: 1000 })) },
        { ...edit, transactions: [] },
        { ...edit, budgets: [] },
    ]) {
        const full = project(snapshot, { floor, from: floor, through }).budget.months;
        const grid = computeRange(snapshot, 2026, 2026).get(2026)!;
        for (const [i, m] of Object.values(full).entries()) {
            expect([
                grid.income[i],
                grid.refunds[i],
                grid.available[i],
                grid.budgetedTotal[i],
                grid.cashDeficit[i],
                grid.overspent[i],
            ]).toEqual(
                [m.inflow, m.refunds, m.available, m.assigned, m.cash_deficit, m.overspent].map(
                    Number,
                ),
            );
            for (const [id, c] of Object.entries(m.categories)) {
                expect(grid.byCategory.get(+id)![i]).toEqual({
                    budgeted: +c.assigned,
                    outflows: +c.outflow,
                    balance: +c.balance,
                });
                expect(grid.net!.get(+id)![i]).toBe(+c.spent);
            }
            for (const [id, g] of Object.entries(m.groups))
                expect(grid.groups!.get(+id)![i]).toEqual({
                    budgeted: +g.assigned,
                    outflows: +g.outflow,
                    balance: +g.positive,
                });
        }
    }
    expect(() => months({ ...source, transactionsTotal: 2 })).toThrow("incomplete_snapshot");
    expect(budgetTable(source, floor, "2026-02").length).toBeLessThan(initial.length);
    expect(budgetTable(source, "2025-12", through).length).toBeGreaterThan(initial.length);
});

it("rejects malformed or unsafe packed tables before rendering", () => {
    const table = vi.spyOn(Session.prototype, "budget_table");
    try {
        for (const [index, value] of [
            [0, 2n],
            [1, -1n],
            [2, -1n],
            [1, 1n],
            [3, 9007199254740992n],
        ] as const) {
            const data = new BigInt64Array(3 + 12 * 6);
            data[0] = 1n;
            data[index] = value;
            table.mockReturnValueOnce(data);
            expect(() => computeRange(buildSnapshot(), 2026, 2026)).toThrow(
                index === 3 ? "Unrepresentable" : "Invalid MFK budget table",
            );
        }
    } finally {
        table.mockRestore();
    }
});

it("previews portable assignments, deletions and rollbacks without a partial ledger calculation", () => {
    const snapshot = budgetFixture();
    const full = buildSnapshot({
        groups: snapshot.groups,
        categories: snapshot.categories,
        transactions: [{ id: 1, accountId: 1, categoryId: 2, date: "2026-01-01", amount: -125 }],
    });
    const cell = snapshot.budgets[0]!;
    for (const budgets of [
        snapshot.budgets,
        [],
        [{ ...cell, amount: 990 }],
        [cell, { ...cell, month: 2 }],
        snapshot.budgets,
    ]) {
        expect(computeRange({ ...snapshot, budgets }, 2020, 2027)).toEqual(
            computeRange({ ...full, budgets }, 2020, 2027),
        );
    }
    expect(() =>
        computeRange({ ...snapshot, budgets: [{ ...cell, amount: 2 ** 53 }] }, 2020, 2027),
    ).toThrow("safe integers");
});

it("shares the ledger across report filters but isolates projections and replacement data", () => {
    const ledger = buildSnapshot();
    const all = economicReport(ledger);
    const account = scopedReport(ledger, { reportAccount: 1 });
    expect(economicReport(account)).toBe(economicReport(ledger, { account: 1 }));
    expect(economicReport(account)).not.toBe(all);
    const dated = scopedReport(account, { reportAsOf: "2026-02-28" });
    expect(economicReport(dated)).toBe(
        economicReport(scopedReport(ledger, { reportAccount: 1, reportAsOf: "2026-02-28" })),
    );
    expect(economicReport(dated)).not.toBe(economicReport(account));
    expect(economicReport({ ...account, transactions: [] })).not.toBe(economicReport(account));
    const execute = vi.spyOn(Session.prototype, "execute");
    try {
        const now = new Date(2026, 1, 1);
        dashboard(ledger, now, [], []);
        dashboard(ledger, now, [], []);
        expect(execute).toHaveBeenCalledTimes(1);
        dashboard(account, now, [], []);
        expect(execute).toHaveBeenCalledTimes(2);
    } finally {
        execute.mockRestore();
    }
});

it("bounds parsed reports without changing recomputed financial results", () => {
    const source = buildSnapshot({
        transactions: [{ id: 1, date: "2025-01-01", amount: -100, categoryId: 2 }],
    });
    const scope = (day: number) =>
        scopedReport(source, {
            reportAsOf: new Date(Date.UTC(2025, 0, day)).toISOString().slice(0, 10),
        });
    const first = scope(1);
    const report = economicReport(first);
    const projection = project(first);
    for (let i = 2; i <= 64; i++) {
        economicReport(scope(i));
        project(scope(i));
    }
    expect(economicReport(first)).toBe(report);
    expect(project(first)).toBe(projection);
    const newest = scope(65);
    const recent = economicReport(newest);
    const latest = project(newest);
    expect(economicReport(first)).not.toBe(report);
    expect(economicReport(first)).toEqual(report);
    expect(project(first)).not.toBe(projection);
    expect(project(first)).toEqual(projection);
    expect(economicReport(newest)).toBe(recent);
    expect(project(newest)).toBe(latest);
});

it("releases the previous local session only when the floor changes", () => {
    const source = buildSnapshot();
    const free = vi.spyOn(Session.prototype, "free");
    try {
        const initial = project(source);
        economicReport(source);
        expect(free).not.toHaveBeenCalled();
        project(source, { floor: "2025-01" });
        expect(free).toHaveBeenCalledOnce();
        expect(project(source)).toEqual(initial);
        expect(free).toHaveBeenCalledTimes(2);
    } finally {
        free.mockRestore();
    }
});

it("uses indexed history only with a matching total and sends grid assignments separately", () => {
    const source = buildSnapshot({
        transactions: [
            {
                id: 1,
                date: "2026-03-31",
                amount: -305,
                categoryId: 2,
                hidden: false,
                splits: [],
                refundAmounts: {},
                refundIds: [],
            },
        ],
        budgets: [{ categoryId: 2, year: 2026, month: 3, amount: 800 }],
    });
    const ledger = new Ledger(source.transactions);
    const transactions = nativeSnapshot(source, ledger, 1).transactions;
    const open = vi.spyOn(ledger, "session");
    const copy = { ...source, transactions };
    expect(project(copy).analytics.totals.expense).toBe("305");
    expect(open).not.toHaveBeenCalled();
    const indexed = { ...copy, transactionsTotal: 1 };
    const march = computeRange(indexed, 2026, 2026).get(2026)!.byCategory.get(2)![2];
    expect(march).toEqual({ budgeted: 800, outflows: -305, balance: 495 });
    expect(open).toHaveBeenCalledOnce();
    expect(JSON.parse(open.mock.calls[0]![0])).not.toHaveProperty("snapshot.budgets");
    open.mockRestore();
});

it("reuses a portable basis and sends only changed assignments across month boundaries", () => {
    const snapshot = budgetFixture();
    const january = snapshot.budgets[0]!;
    const february = { ...january, month: 2 };
    const table = vi.spyOn(BudgetBasis.prototype, "table");
    try {
        const moved = computeRange({ ...snapshot, budgets: [february] }, 2020, 2026);
        expect(moved.get(2026)!.byCategory.get(2)!.slice(0, 2)).toEqual([
            { budgeted: 0, outflows: -125, balance: -125 },
            { budgeted: 555, outflows: 0, balance: 555 },
        ]);
        const both = computeRange({ ...snapshot, budgets: [january, february] }, 2020, 2026);
        expect(both.get(2026)!.byCategory.get(2)![1]!.balance).toBe(985);
        expect(table.mock.contexts[1]).toBe(table.mock.contexts[0]);
        expect(table).toHaveBeenLastCalledWith("2026-12", [2n, 2026n, 2n, 555n]);
    } finally {
        table.mockRestore();
    }
});

it("records elapsed time only for the first unedited portable grid", () => {
    const snapshot = budgetFixture();
    const previous = durations.grid;
    durations.grid = 0;
    const clock = vi
        .spyOn(performance, "now")
        .mockReturnValueOnce(40)
        .mockReturnValueOnce(47)
        .mockReturnValue(80);
    try {
        budgetTable(snapshot, "2020-01", "2026-01");
        expect(durations.grid).toBe(7);
        budgetTable(snapshot, "2020-01", "2026-02");
        expect(durations.grid).toBe(7);
    } finally {
        clock.mockRestore();
        durations.grid = previous;
    }
});
