import { categoryUsage } from "./splits.js";
import { useStore } from "../store.js";
import { budgetYears } from "./budget.js";
import { expect, it, vi } from "vitest";
import { Ledger, LedgerPage } from "../../mfk/mfk_wasm.js";
import {
    LedgerFill,
    nativeSnapshot,
    ledgers,
    packets,
    peekSeed,
    registerSeed,
    takeSeed,
    withBudgets,
    scopedReport,
    transactionDate,
} from "./ledger.js";
import { budgetTable, project, balances, historyIncomplete } from "./kernel.js";
import { buildSnapshot } from "../test/render.js";
import type { Transaction, TransactionPage } from "../types.js";

function seedPage() {
    return new LedgerPage(
        Uint8Array.from(
            atob("TUZLTAEDAQYKMjAyNi0wMy0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAQQCAAAAAAAAAAAA"),
            (c) => c.charCodeAt(0),
        ),
    );
}

function fixture() {
    const packet = Uint8Array.from(
        atob(
            "TUZLTAEDAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAIGAQNhYmMKxwEACAEDeHl6BC0AAQEyZA==",
        ),
        (c) => c.charCodeAt(0),
    );
    const native = new LedgerPage(packet);
    const page: TransactionPage = { total: 3, rows: native.window(0, 2) as Transaction[] };
    packets.set(page, native);
    const seed: Transaction[] = [
        {
            ...page.rows[1]!,
            id: 3,
            date: "2026-03-01",
            categoryId: 2,
            splits: [],
            refundAmounts: {},
            refundIds: [],
        },
    ];
    const all = [...page.rows].reverse().concat(seed);
    return { seed, page, all };
}

it("uses the native ledger for reports and grids without re-encoding transaction history", () => {
    const { seed, page, all } = fixture();
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    fill.commit(seed, all, true);
    const index = ledgers.get(all)!;
    expect(index.lookup(1n)).toMatchObject({ description: "Чай" });
    expect(Array.from(index.select({ query: "  ЧАЙ ", categories: [5], accounts: [1] }))).toEqual([
        1, 0,
    ]);
    expect(
        Array.from(
            index.select({
                query: "#1",
                dates: ["2026-02-01", "2026-02-01"],
                currencies: ["RUB"],
                accountCurrencies: [[1, "RUB"]],
            }),
        ),
    ).toEqual([0]);
    expect(Array.from(index.select({ query: "#2", cards: ["1234"] }))).toEqual([1]);
    expect(Array.from(index.select({ uncategorized: true }))).toEqual([]);
    expect(Array.from(index.select({ query: "#2", accounts: [2] }))).toEqual([]);
    const session = vi.spyOn(index, "session");
    const base = buildSnapshot();
    base.categories.push({ ...base.categories[1]!, id: 5 });
    const state = { ...base, transactions: all, transactionsTotal: 3 };
    const copy = { ...state, transactions: [...all] };
    expect(project(state)).toEqual(project(copy));
    expect(budgetTable(state, "2026-01", "2026-03")).toEqual(
        budgetTable(copy, "2026-01", "2026-03"),
    );
    expect(session).toHaveBeenCalledTimes(2);
    for (const [metadata] of session.mock.calls) expect(metadata).not.toContain("Чай");
    expect(() =>
        index.session(JSON.stringify({ floor: "2026-01", snapshot: { transactionsTotal: 4 } })),
    ).toThrow();
});

it("does not bind stale pages, overlaps or mixed representations to an edited snapshot", () => {
    const { seed, page, all } = fixture();
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    fill.commit([...seed], all, true);
    expect(ledgers.has(all)).toBe(false);
    const overlap = new LedgerFill(seed, 3);
    overlap.append(fixture().page);
    overlap.append(fixture().page);
    overlap.append(page);
    overlap.commit(seed, all, true);
    expect(ledgers.has(all)).toBe(false);
    registerSeed(seed, seedPage());
    const legacy = new LedgerFill(seed, 3);
    legacy.append(page);
    legacy.commit(seed, all, true);
    expect(peekSeed(seed)).toBeDefined();
    expect(ledgers.has(all)).toBe(false);
    expect(() => new Ledger(seed).append(packets.get(fixture().page)!)).not.toThrow();
});

it("does not publish an initial partial page as complete", () => {
    const { page, all } = fixture();
    const initial = all.slice(0, 2);
    registerSeed(initial, packets.get(page)!);
    expect(ledgers.has(initial)).toBe(false);
});

it("transfers ownership of seed and packet only once per fill", () => {
    const { seed, page, all } = fixture();
    registerSeed(seed, seedPage());
    const initial = peekSeed(seed);
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    expect(packets.has(page)).toBe(false);
    expect(peekSeed(seed)).toBeUndefined();
    fill.commit(seed, all, true);
    expect(ledgers.get(all)).toBe(initial);
    expect(initial?.lookup(1n)).toMatchObject({ amount: -123 });
});

it("keeps an independent seed for retry while the original ledger grows", () => {
    const { seed, page } = fixture();
    expect(takeSeed(seed, true)).toBeUndefined();
    expect(peekSeed(seed)).toBeUndefined();
    registerSeed(seed, seedPage());
    const target = takeSeed(seed, true)!;
    target.append(packets.get(page)!);
    const retry = takeSeed(seed)!;
    expect(retry.lookup(3n)).toMatchObject({ date: "2026-03-01" });
    expect(retry.lookup(1n)).toBeNull();
    expect(takeSeed(seed)).toBeUndefined();
});

it("abandons a generation on a changed total without consuming later packets", () => {
    const { seed, page, all } = fixture();
    const fill = new LedgerFill(seed, 3);
    page.total = 4;
    fill.append(page);
    const later = fixture().page;
    fill.append(later);
    expect(packets.has(page)).toBe(true);
    expect(packets.has(later)).toBe(true);
    fill.commit(seed, all, true);
    expect(ledgers.has(all)).toBe(false);
});

it("rejects an overlapping packet even when the advertised row counts add up", () => {
    const { page, all } = fixture();
    const overlap = [all[1]!];
    const fill = new LedgerFill(overlap, 3);
    fill.append(page);
    fill.commit(overlap, all, true);
    expect(ledgers.has(all)).toBe(false);
});

it("requires both the merged row count and advertised total before publishing", () => {
    const { seed, page, all } = fixture();
    const edited = all.slice(1);
    const fill = new LedgerFill(seed, 3);
    fill.append(page);
    fill.commit(seed, edited, true);
    expect(ledgers.has(edited)).toBe(false);

    const short = new LedgerFill(seed, 4);
    const partial = fixture().page;
    partial.total = 4;
    short.append(partial);
    short.commit(seed, all, true);
    expect(ledgers.has(all)).toBe(false);
});

it("normalizes native row metadata and only indexes fully materialized history", () => {
    const { all } = fixture();
    const ledger = new Ledger(all);
    const base = buildSnapshot({ connections: [{ id: 8 }] });
    const partial = nativeSnapshot(base, ledger, 3, { loaded: 2, current: () => 3 });
    expect(historyIncomplete(partial)).toBe(true);
    expect(partial.transactions.map((row) => row.id)).toEqual([2, 3]);
    expect(ledgers.has(partial.transactions)).toBe(false);
    expect(transactionDate(partial, "1")).toBe("2026-02-01");
    const state = withBudgets(nativeSnapshot(base, ledger, 3), []);
    expect(state.connections).toEqual(base.connections);
    expect(ledgers.get(state.transactions)).toBe(ledger);
    const [first, second] = state.transactions;
    for (const field of ["bankUrl", "card", "currency", "refundPartId"])
        expect(first).not.toHaveProperty(field);
    expect(second).toMatchObject({ bankUrl: "https://example.org", card: "1234", currency: "RUB" });
    for (const fact of ["3x", "x3", "999"]) expect(transactionDate(state, fact)).toBeUndefined();
    delete base.connections;
    expect(withBudgets(nativeSnapshot(base, ledger, 3), [])).not.toHaveProperty("connections");
});

it("opens complete projections without materializing the ledger in JS", async () => {
    const { seed, page, all } = fixture();
    const base = buildSnapshot();
    base.categories.push({ ...base.categories[1]!, id: 5 });
    const state = { ...base, transactions: seed, transactionsTotal: 3 };
    registerSeed(seed, seedPage());
    const reference = { ...state, transactions: all };
    useStore.setState({ snapshot: state });
    const materialize = vi.spyOn(Ledger.prototype, "window");
    await useStore
        .getState()
        .fillTransactions(undefined, new Map([[1, Promise.resolve(page)]]), true);
    const complete = useStore.getState().snapshot!;
    expect(historyIncomplete(complete)).toBe(false);
    expect(categoryUsage(complete)).toEqual(categoryUsage(reference));
    expect(budgetYears(complete, 2026, 2026)).toEqual(budgetYears(reference, 2026, 2026));
    expect(project(complete)).toEqual(project(reference));
    expect(balances(complete)).toEqual(balances(reference));
    expect(budgetTable(complete, "2026-01", "2026-03")).toEqual(
        budgetTable(reference, "2026-01", "2026-03"),
    );
    const scoped = scopedReport(complete, { reportAccount: 1 });
    expect(project(scoped)).toEqual(project({ ...reference, reportAccount: 1 }));
    expect(transactionDate(scoped, "3")).toBe("2026-03-01");
    expect(transactionDate(scoped, "opening:1")).toBeUndefined();
    expect(materialize).not.toHaveBeenCalled();
    expect(scoped.transactions).toBe(complete.transactions);
    expect(complete.transactions.map((t) => t.id)).toEqual([1, 2, 3]);
    expect(complete.transactions).toBe(complete.transactions);
    expect(materialize).toHaveBeenCalledTimes(1);
    materialize.mockRestore();
});

it("falls back to fresh reads on mixed servers and rejects truncated native fills", async () => {
    const { seed, page } = fixture();
    const start = () => {
        registerSeed(seed, seedPage());
        useStore.setState({
            snapshot: { ...buildSnapshot(), transactions: seed, transactionsTotal: 4 },
        });
    };
    start();
    page.total = 4;
    await useStore
        .getState()
        .fillTransactions(undefined, new Map([[1, Promise.resolve(page)]]), true);
    expect(useStore.getState().toast?.title).toBe("Failed to load older transactions");
    start();
    const { api } = await import("../api.js");
    const read = vi.spyOn(api, "transactions").mockResolvedValueOnce({ rows: [], total: 1 });
    await useStore
        .getState()
        .fillTransactions(undefined, new Map([[1, Promise.resolve({ rows: [], total: 1 })]]), true);
    expect(read).toHaveBeenCalledOnce();
    read.mockRestore();
});

it.each([true, "staged"] as const)(
    "protects projections during a partial %s fill",
    async (mode) => {
        const { seed, page } = fixture();
        registerSeed(seed, seedPage());
        const state = { ...buildSnapshot(), transactions: seed, transactionsTotal: 5002 };
        useStore.setState({ snapshot: state });
        page.total = 5002;
        vi.spyOn(packets.get(page)!, "count").mockReturnValueOnce(5000);
        const { api } = await import("../api.js");
        const read = vi.spyOn(api, "transactions").mockImplementationOnce(async () => {
            expect(useStore.getState().txProgress?.loaded).toBe(5001);
            const current = useStore.getState().snapshot!;
            if (mode === "staged") {
                expect(historyIncomplete(current)).toBe(true);
                expect(current.transactions.map((t) => t.id)).toEqual([1, 2, 3]);
            } else expect(current).toBe(state);
            throw new Error("offline");
        });
        await useStore
            .getState()
            .fillTransactions(undefined, new Map([[1, Promise.resolve(page)]]), mode);
        expect(read).toHaveBeenCalledOnce();
        expect(useStore.getState().toast?.content).toContain("offline");
        expect(historyIncomplete(state)).toBe(true);
        read.mockRestore();
    },
);

it("sorts expanded pairs and splits as units and resolves off-window selections", async () => {
    const { ledgerTable } = await import("./ledgerTable.js");
    const { all } = fixture();
    const rows = all.map((t, i) =>
        i === 0 ? t : { ...t, transferId: "pair", amount: i === 1 ? 150 : -100 },
    );
    const ledger = new Ledger(rows);
    const view = ledgerTable(ledger, {
        filter: {},
        range: [null, null],
        transfers: true,
        expanded: ["pair", "s1"],
        sort: { column: "Amount", direction: "ascending" },
    });
    expect(Array.from(view.selectionKeys, (_, i) => view.selectionKeys.at(i))).toEqual([
        1,
        null,
        null,
        "pair",
        null,
        null,
    ]);
    expect(view.slice(1, 6).map((t) => t.kind)).toEqual([
        "split",
        "split",
        "transfer",
        "leg",
        "leg",
    ]);
    expect(view.selectedRows(new Set(["pair"])).map((t) => t.id)).toEqual([3, 2]);
    expect(view.selectedRows(new Set([2, 1])).map((t) => t.id)).toEqual([1, 2]);
    expect(view.amount).toBe(-73);
    expect(view.selectionKeys.indexOf(1)).toBe(0);
    expect(view.selectionKeys.indexOf(3)).toBe(4);
    expect(view.selectionKeys.indexOf(2)).toBe(5);
    expect(view.selectionMembers.has("pair")).toBe(true);
    expect([...view.selectionMembers.keys()]).toEqual([1, "pair"]);
    expect(view.bulk(new Set<number | string>(["pair", 1])).ids).toEqual([1, 3, 2]);
});

it.each([true, false])(
    "rejects same-count concurrent changes with at most one retry (%s)",
    async (retry) => {
        const { seed, page } = fixture();
        const state = { ...buildSnapshot(), transactions: seed, transactionsTotal: 3 };
        registerSeed(seed, seedPage());
        const { revisions } = await import("./ledger.js");
        revisions.set(state, "11");
        revisions.set(page, "12");
        useStore.setState({ snapshot: state });
        const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
        await useStore
            .getState()
            .fillTransactions(undefined, new Map([[1, Promise.resolve(page)]]), "staged", retry);
        expect(load).toHaveBeenCalledTimes(retry ? 1 : 0);
        expect(useStore.getState().snapshot).toBe(state);
        expect(historyIncomplete(state)).toBe(true);
        load.mockRestore();
    },
);

it("filters private link ids and hidden overlays without adding hidden facts to the book", async () => {
    const { ledgerTable } = await import("./ledgerTable.js");
    const { seed, all } = fixture();
    const ledger = new Ledger(all);
    const hidden = [{ ...seed[0]!, id: 4, hidden: true }];
    const query = {
        filter: { ids: [4, 3] },
        hidden,
        range: [null, null],
        transfers: false,
        expanded: [],
        sort: null,
    };
    const visible = ledgerTable(ledger, query, hidden);
    expect(visible.hiddenCount).toBe(1);
    expect(visible.count).toBe(1);
    const both = ledgerTable(ledger, { ...query, showHidden: true }, hidden);
    expect(both.slice(0, 3).map((item) => item.key)).toEqual(["t4", "t3"]);
    expect(both.selectedRows(new Set([4]))).toEqual(hidden);
    expect(ledger.lookup(4n)).toBeNull();
});

it("uses the report floor for both bounds of an empty native ledger", () => {
    const empty = buildSnapshot({ transactions: [], transactionsTotal: 0 });
    const native = nativeSnapshot(empty, new Ledger([]), 0);
    expect(project(native, { floor: "2026-03" })).toEqual(
        project(empty, { from: "2026-03", through: "2026-03", floor: "2026-03" }),
    );
});

it("excludes orphan transfers from selection and locates only displayed transaction rows", async () => {
    const { ledgerTable } = await import("./ledgerTable.js");
    const { seed } = fixture();
    const row = seed[0]!;
    const ledger = new Ledger([
        { ...row, id: 1, transferId: "orphan" },
        { ...row, id: 2, transferId: "pair", amount: -305 },
        { ...row, id: 3, transferId: "pair", amount: 305 },
    ]);
    const hidden = [
        { ...row, id: 4, hidden: true },
        { ...row, id: 5, hidden: true },
    ];
    const query = {
        filter: {},
        range: [null, null],
        transfers: true,
        expanded: [],
        sort: null,
        hidden,
        showHidden: true,
    };
    const view = ledgerTable(ledger, query, hidden);
    expect(view.lookup(5)).toBe(hidden[1]);
    expect(view.lookup(99)).toBeUndefined();
    expect(view.selectionKeys.at(3)).toBeNull();
    expect(view.selectionKeys.indexOf(1)).toBe(3);
    expect(view.selectionKeys.indexOf(2)).toBe(-1);
    expect([...view.selectionMembers.keys()]).toEqual([5, 4, "pair"]);
    const expanded = ledgerTable(ledger, { ...query, expanded: ["pair"] }, hidden);
    expect(expanded.bulk(new Set([3, 2])).ids).toEqual([2, 3]);
});
