import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "../test/render.js";

const state = useStore.getState;

beforeEach(() => {
    resetStore();
    setPath("/transactions");
    seed({ transactions: [tx(1), tx(2)] });
});
afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it("serializes a bulk change between edits to different selected rows", async () => {
    let release!: () => void;
    const patch = vi
        .spyOn(api, "patchTx")
        .mockResolvedValue({})
        .mockReturnValueOnce(
            new Promise((resolve) => {
                release = () => resolve({});
            }),
        );
    const bulk = vi.spyOn(api, "bulkTransactions").mockRejectedValue(new Error("conflict"));
    const first = state().updateTransaction(2, { comment: "before" });
    const hide = state().bulkTransactions("hide", [1, 2], [null, null]);
    const failure = expect(hide).rejects.toThrow("conflict");
    const last = state().updateTransaction(1, { comment: "after" });
    await Promise.resolve();
    await Promise.resolve();
    expect(bulk).not.toHaveBeenCalled();
    expect(patch).toHaveBeenCalledTimes(1);
    release();
    await Promise.all([first, failure, last]);
    expect(bulk).toHaveBeenCalledExactlyOnceWith("hide", [1, 2], [null, null]);
    expect(patch).toHaveBeenLastCalledWith(1, { comment: "after" });
    expect(state().snapshot?.transactions).toEqual([
        tx(1, { comment: "after" }),
        tx(2, { comment: "before" }),
    ]);
    expect(state().hiddenTx).toBeNull();
});

it("does not send a queued bulk delete after logout", async () => {
    const bulk = vi.spyOn(api, "bulkTransactions").mockResolvedValue({ affected: 1 });
    const deleting = state().bulkTransactions("delete", [2], [null]);
    state().logout();
    await expect(deleting).rejects.toThrow("session changed");
    expect(bulk).not.toHaveBeenCalled();
    expect(state().snapshot).toBeNull();
});

it("discards bulk confirmations from a previous session", async () => {
    const next = tx(1, { amount: 2900 });
    vi.spyOn(api, "bulkTransactions").mockImplementation(async () => {
        state().logout();
        seed({ transactions: [next] });
        return { affected: 1 };
    });
    await expect(state().bulkTransactions("delete", [1], [null])).rejects.toThrow(
        "session changed",
    );
    expect(state().snapshot?.transactions).toEqual([next]);
});

it("restarts an incomplete ledger at the new offset after a bulk hide", async () => {
    useStore.setState({
        snapshot: buildSnapshot({ transactions: [tx(2), tx(3)], transactionsTotal: 3 }),
        txProgress: { loaded: 2, total: 3 },
    });
    vi.spyOn(api, "bulkTransactions").mockResolvedValue({ affected: 1 });
    const page = vi.spyOn(api, "transactions").mockResolvedValue({ rows: [tx(1)], total: 2 });
    const reload = vi.spyOn(api, "snapshot").mockRejectedValue(new Error("unexpected reload"));
    await state().bulkTransactions("hide", [2], [null]);
    await vi.waitFor(() => expect(state().txProgress).toBeNull());
    expect(page).toHaveBeenCalledWith(expect.objectContaining({ offset: 1 }));
    expect(reload).not.toHaveBeenCalled();
    expect(state().snapshot).toMatchObject({ transactions: [tx(1), tx(3)], transactionsTotal: 2 });
    expect(state().hiddenTx).toEqual([tx(2, { hidden: true })]);
});

it("restores a previously unloaded refund that arrived during a rejected deletion", async () => {
    const purchase = tx(1, { refundIds: [4] });
    seed({ transactions: [purchase] });
    let fail!: (error: Error) => void;
    vi.spyOn(api, "deleteTx").mockReturnValue(
        new Promise((_, reject) => {
            fail = reject;
        }),
    );
    const deleting = state().deleteTransaction(1);
    expect(state().snapshot?.transactionsTotal).toBe(0);
    const credit = tx(4, { amount: 200, hidden: true, categoryId: 3 });
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [credit], total: 1 });
    await state().loadHiddenTx();
    fail(new Error("denied"));
    await expect(deleting).resolves.toBe(false);
    expect(state().snapshot?.transactions).toEqual([purchase]);
    expect(state().hiddenTx).toEqual([{ ...credit, refundOfId: 1 }]);
});

it("clears only the deleted adjustment from reconciliation history", async () => {
    setPath("/demo");
    seed({ accounts: [{ id: 1, openingBalance: 1050 }] });
    await expect(state().reconcileAccount(1, 1250)).resolves.toEqual({ delta: 200 });
    await expect(state().reconcileAccount(1, 1200)).resolves.toEqual({ delta: -50 });
    await state().deleteTransaction(1);
    expect(await state().reconcileHistory(1)).toMatchObject([
        { adjustmentTxId: 2, computedBalance: 1250, actualBalance: 1200 },
        { adjustmentTxId: null, computedBalance: 1050, actualBalance: 1250 },
    ]);
});
