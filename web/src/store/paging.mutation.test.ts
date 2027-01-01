import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LedgerPage } from "../../mfk/mfk_wasm.js";
import { api } from "../api.js";
import { ledgerRows, ledgers, packets, registerSeed, revisions } from "../engine/ledger.js";
import * as local from "../engine/localTable.js";
import { refreshLive, TX_CHUNK, TX_FLUSH_MS, useStore } from "../store.js";
import { budgetFixture } from "../test/budgetView.js";
import { buildSnapshot, resetStore, setPath, tx } from "../test/render.js";
import type { TransactionPage } from "../types.js";

const state = useStore.getState;
const snapshot = () => state().snapshot!;

beforeEach(() => {
    resetStore();
    setPath("/transactions");
    localStorage.setItem("monori_token", "owner");
});
afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    localStorage.clear();
    setPath("/");
});

// The MFKL fixture in engine/ledger.test.ts represents one -123 purchase.
// Repeat its fields with distinct positive postcard ids for a full 100-row seed.
function packet(newest: number, count: number) {
    const bytes = Array.from(
        atob("TUZLTAEDAQYKMjAyNi0wMy0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAQQCAAAAAAAAAAAA"),
        (c) => c.charCodeAt(0),
    );
    const page = [...bytes.slice(0, 5), 101, count];
    for (let id = newest; id > newest - count; id--) {
        if (id > 63) page.push(id * 2, 1);
        else page.push(id * 2);
        page.push(...bytes.slice(8));
    }
    return new LedgerPage(Uint8Array.from(page));
}
function start() {
    const first = packet(101, 100);
    const initial = buildSnapshot({
        transactions: ledgerRows.parse(first.window(0, 100)).reverse(),
        transactionsTotal: 101,
    });
    registerSeed(initial.transactions, first);
    revisions.set(initial, "v1");
    useStore.setState({ snapshot: initial, loading: false });
    return initial;
}
function lastPage(revision = "v1") {
    const last = packet(1, 1);
    const result = { rows: ledgerRows.parse(last.window(0, 1)), total: 101 };
    packets.set(result, last);
    revisions.set(result, revision);
    return result;
}

it("merges ordinary fills in order and publishes the completed transaction index", async () => {
    start();
    const page = lastPage("v2");
    vi.spyOn(api, "transactions").mockResolvedValue(page);
    const reload = vi.spyOn(api, "snapshot").mockRejectedValue(new Error("unexpected reload"));
    await state().fillTransactions();
    expect(reload).not.toHaveBeenCalled();
    expect(snapshot().transactions).toHaveLength(101);
    expect(snapshot().transactions[0]).toMatchObject({ id: 1, amount: -123 });
    const index = ledgers.get(snapshot().transactions);
    expect(index?.lookup(1n)).toMatchObject({ amount: -123 });
    expect(index?.lookup(101n)).toMatchObject({ amount: -123 });
    expect(state().txProgress).toBeNull();
});

it.each(["total", "representation", "edit", "edit and revision"])(
    "re-reads a native page after a change to the %s",
    async (reason) => {
        start();
        const stale = lastPage(reason === "edit and revision" ? "v2" : "v1");
        if (reason === "total") stale.total++;
        if (reason === "representation") packets.delete(stale);
        const page = vi
            .spyOn(api, "transactions")
            .mockResolvedValueOnce(stale)
            .mockResolvedValue({ rows: [tx(1, { date: "2026-02-28", amount: -350 })], total: 101 });
        const reload = vi.spyOn(api, "snapshot").mockRejectedValue(new Error("unexpected reload"));
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        const fill = state().fillTransactions(undefined, undefined, true);
        if (reason.startsWith("edit")) await state().updateTransaction(2, { comment: "keep" });
        await fill;
        expect(reload).not.toHaveBeenCalled();
        expect(page).toHaveBeenCalledTimes(2);
        expect(snapshot().transactions[0]).toMatchObject({ id: 1, amount: -350 });
        if (reason.startsWith("edit")) expect(snapshot().transactions[1]?.comment).toBe("keep");
        expect(state().toast).toBeNull();
    },
);

it("does not persist native rows outside SQLite or reuse a consumed packet", async () => {
    const save = vi.spyOn(local, "saveTable").mockResolvedValue();
    const pages = new Map([[100, Promise.resolve(lastPage())]]);
    const read = vi
        .spyOn(api, "transactions")
        .mockResolvedValue({ rows: [tx(1, { date: "2026-02-28", amount: -345 })], total: 101 });
    start();
    await state().fillTransactions(undefined, pages, true);
    expect(snapshot().transactions[0]?.amount).toBe(-123);
    expect(save).not.toHaveBeenCalled();
    expect(read).not.toHaveBeenCalled();
    start();
    await state().fillTransactions(undefined, pages, true);
    expect(snapshot().transactions[0]?.amount).toBe(-345);
    expect(state().toast).toBeNull();
});

function persisted(delay?: Promise<void>) {
    localStorage.setItem("monori_ledger_storage", "sqlite");
    start();
    vi.spyOn(local, "restoreTable").mockImplementation(
        async (token, revision, owner, chunk, hydrate) => {
            await delay;
            return new local.LocalTable(
                { total: 101, bounds: [], summary: {}, facets: {} },
                new BigInt64Array(),
                new Uint32Array(),
                token,
                revision,
                owner.transactions,
                chunk,
                hydrate,
            );
        },
    );
    vi.spyOn(local, "saveTable").mockResolvedValue();
}

it("restores a cached window without fetching, then hydrates it before editing", async () => {
    persisted();
    const read = vi.spyOn(api, "transactions").mockResolvedValue(lastPage());
    const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
    await state().fillTransactions(undefined, undefined, "staged");
    expect(read).not.toHaveBeenCalled();
    expect(state().txProgress).toBeNull();
    await state().updateTransaction(1, { amount: -600 });
    expect(read).toHaveBeenCalledOnce();
    expect(patch).toHaveBeenCalledWith(1, { amount: -600 });
    expect(snapshot().transactions[0]).toMatchObject({ id: 1, amount: -600 });
});

it("does not submit even a visible edit if local history cannot resume", async () => {
    persisted();
    vi.spyOn(api, "transactions").mockRejectedValue(new Error("offline"));
    const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
    await state().fillTransactions(undefined, undefined, "staged");
    await state().updateTransaction(2, { amount: -600 });
    expect(patch).not.toHaveBeenCalled();
    expect(snapshot().transactions[0]).toMatchObject({ id: 2, amount: -123 });
    expect(state().toast).toMatchObject({ title: "Transaction was not saved", theme: "danger" });
});

it.each(["generation", "snapshot"])(
    "ignores a cached hydration callback for a replaced %s",
    async (reason) => {
        persisted();
        const read = vi.spyOn(api, "transactions").mockRejectedValue(new Error("offline"));
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        await state().fillTransactions(undefined, undefined, "staged");
        if (reason === "generation") {
            vi.spyOn(api, "snapshot").mockRejectedValue(new Error("unavailable"));
            await state().load();
        }
        const edit = state().updateTransaction(1, { amount: -600 });
        if (reason === "snapshot") useStore.setState({ snapshot: { ...snapshot() } });
        await edit;
        expect(read).not.toHaveBeenCalled();
        expect(snapshot().transactions[0]?.id).toBe(2);
    },
);

it("keeps the newer staged start when the same seed is reopened during restore", async () => {
    let release!: () => void;
    persisted(
        new Promise<void>((resolve) => {
            release = resolve;
        }),
    );
    vi.spyOn(api, "snapshot").mockResolvedValue(snapshot());
    const first = state().fillTransactions(undefined, undefined, "staged");
    await state().load({ ledgerEntry: true });
    release();
    await first;
    expect(state().txProgress).toMatchObject({
        loaded: 100,
        total: 101,
        start: expect.any(Function),
    });
});

it("drops a pending restore after reset instead of continuing the previous fill", async () => {
    persisted();
    vi.mocked(local.restoreTable).mockResolvedValue(undefined);
    const read = vi.spyOn(api, "transactions").mockRejectedValue(new Error("offline"));
    const fill = state().fillTransactions(undefined, undefined, "staged");
    resetStore();
    await fill;
    expect(read).not.toHaveBeenCalled();
    expect(state().toast).toBeNull();
    expect(state().snapshot).toBeNull();
});

it("flushes a full chunk at the time limit and preserves the larger known total", async () => {
    vi.useFakeTimers({ toFake: ["performance"] });
    useStore.setState({ snapshot: buildSnapshot({ transactionsTotal: TX_CHUNK + 5 }) });
    const rows = Array.from({ length: TX_CHUNK }, (_, i) => tx(i + 2));
    vi.spyOn(api, "transactions")
        .mockImplementationOnce(async () => {
            vi.advanceTimersByTime(TX_FLUSH_MS);
            return { total: TX_CHUNK + 1, rows };
        })
        .mockRejectedValue(new Error("offline"));
    await state().fillTransactions();
    expect(state().toast?.content).toContain("offline");
    expect(snapshot().transactions).toHaveLength(TX_CHUNK);
    expect(snapshot().transactionsTotal).toBe(TX_CHUNK + 5);
});

it("cancels a queued page when a live refresh takes over", async () => {
    useStore.setState({ snapshot: buildSnapshot({ transactionsTotal: 2 }), loading: false });
    const latest = buildSnapshot({ transactions: [tx(9)] });
    vi.spyOn(api, "snapshot").mockResolvedValue(latest);
    const read = vi.spyOn(api, "transactions").mockResolvedValue({ rows: [tx(1)], total: 2 });
    let release!: (value: TransactionPage | null) => void;
    const queued = new Promise<TransactionPage | null>((resolve) => {
        release = resolve;
    });
    const refreshing = refreshLive(() => true);
    const filling = state().fillTransactions(undefined, new Map([[0, queued]]));
    await expect(refreshing).resolves.toBe(true);
    release(null);
    await filling;
    expect(read).not.toHaveBeenCalled();
    expect(snapshot()).toBe(latest);
});

it.each(["sqlite", "memory"])("stops speculation at the first short %s window", async (storage) => {
    localStorage.setItem("monori_ledger_storage", storage);
    const view = { ...budgetFixture(), transactionsTotal: 4 };
    const first = buildSnapshot({ transactions: [tx(4)], transactionsTotal: 4 });
    vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(first);
    const page = vi
        .spyOn(api, "transactions")
        .mockResolvedValueOnce({ rows: [tx(3)], total: 4 })
        .mockRejectedValue(new Error("extra page"));
    await state().load({ budgetFloor: 2020, prefetch: true });
    await Promise.resolve();
    expect(page).toHaveBeenCalledTimes(storage === "sqlite" ? 0 : 1);
    expect(snapshot()).toBe(view);
    expect(state().txProgress).toBeNull();
});

it("uses a fresh ledger request after a revision conflict on a non-staged load", async () => {
    const first = start();
    const fresh = buildSnapshot({ transactions: [tx(1)] });
    const read = vi.spyOn(api, "snapshot").mockResolvedValueOnce(first).mockResolvedValue(fresh);
    vi.spyOn(api, "transactions").mockResolvedValue(lastPage("v2"));
    await state().load();
    await vi.waitFor(() => expect(snapshot()).toBe(fresh));
    expect(read).toHaveBeenCalledTimes(2);
    expect(read).toHaveBeenLastCalledWith({ light: true });
    expect(state().txProgress).toBeNull();
    expect(state().toast).toBeNull();
});

it("continues paging a replacement snapshot rather than adopting the old table", async () => {
    persisted();
    const pending = state().fillTransactions(undefined, undefined, "staged");
    useStore.setState({ snapshot: buildSnapshot({ transactions: [tx(8)], transactionsTotal: 2 }) });
    vi.spyOn(api, "transactions")
        .mockResolvedValueOnce(lastPage())
        .mockResolvedValue({ rows: [tx(7)], total: 2 });
    await pending;
    expect(snapshot().transactions).toEqual([tx(7), tx(8)]);
    expect(state().txProgress).toBeNull();
});

it("clears old progress when the replacement already contains every row", async () => {
    useStore.setState({
        snapshot: buildSnapshot({ transactions: [tx(2)] }),
        txProgress: { loaded: 1, total: 2 },
    });
    await state().fillTransactions();
    expect(state().txProgress).toBeNull();
    expect(snapshot().transactions).toEqual([tx(2)]);
});
