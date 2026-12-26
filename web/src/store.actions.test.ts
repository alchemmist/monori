import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/transactions");
});

afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it("stores the server profile after changing the default account", async () => {
    const user = { id: 8, email: "user@example.com", defaultAccountId: 7 };
    const patch = vi.spyOn(api, "authPatchMe").mockResolvedValue(user);
    expect(await useStore.getState().patchMe({ defaultAccountId: 7 })).toEqual(user);
    expect(patch).toHaveBeenCalledWith({ defaultAccountId: 7 });
    expect(useStore.getState().user).toEqual(user);
});

it("returns suggested pairs and dismisses the selected pair in debit-credit order", async () => {
    const suggestions = {
        rows: [{ outTxId: 8, inTxId: 3, amount: 500, days: 1 }],
        transactions: [tx(8, { amount: -500 }), tx(3, { amount: 500 })],
    };
    vi.spyOn(api, "transferSuggestions").mockResolvedValue(suggestions);
    const dismiss = vi.spyOn(api, "dismissTransferSuggestion").mockResolvedValue({ ok: true });
    const store = useStore.getState();
    expect(await store.transferSuggestions()).toEqual(suggestions);
    await store.dismissTransferSuggestion(8, 3);
    expect(dismiss).toHaveBeenCalledWith({ outTxId: 8, inTxId: 3 });
});

it("refreshes the ledger only when transfer detection actually merged rows", async () => {
    const store = useStore.getState();
    const load = vi.spyOn(store, "load").mockResolvedValue(null);
    const suggested = { merged: [], suggested: 2 };
    const merged = { merged: ["pair"], suggested: 1 };
    vi.spyOn(api, "detectTransfers").mockResolvedValueOnce(suggested).mockResolvedValueOnce(merged);
    expect(await store.detectTransfers()).toEqual(suggested);
    expect(load).not.toHaveBeenCalled();
    expect(await store.detectTransfers()).toEqual(merged);
    expect(load).toHaveBeenCalledOnce();
});

it("keeps demo transfer discovery and dismissal offline", async () => {
    setPath("/demo/transactions");
    const suggest = vi.spyOn(api, "transferSuggestions");
    const dismiss = vi.spyOn(api, "dismissTransferSuggestion");
    const detect = vi.spyOn(api, "detectTransfers");
    const store = useStore.getState();
    expect(await store.transferSuggestions()).toEqual({ rows: [], transactions: [] });
    expect(await store.detectTransfers()).toEqual({ merged: [], suggested: 0 });
    await store.dismissTransferSuggestion(1, 2);
    expect(suggest).not.toHaveBeenCalled();
    expect(dismiss).not.toHaveBeenCalled();
    expect(detect).not.toHaveBeenCalled();
});

it.each(["/demo", "/app"])("archives only the requested goal on %s", async (path) => {
    setPath(path);
    const before = seed({
        groups: [{ id: 1, kind: "goal" }],
        categories: [
            { id: 3, groupId: 1, name: "Car" },
            { id: 4, groupId: 1, name: "Trip" },
        ],
    });
    const archive = vi.spyOn(api, "archiveGoal").mockResolvedValue({ ok: true });
    await useStore.getState().archiveGoal(4);
    if (path === "/demo") expect(archive).not.toHaveBeenCalled();
    else expect(archive).toHaveBeenCalledWith(4);
    expect(useStore.getState().snapshot?.categories).toEqual([
        before.categories[0],
        { ...before.categories[1], archived: true, goalStatus: "archived" },
    ]);
});

it.each(["/demo", "/app"])(
    "rejects an unavailable refund source before linking on %s",
    async (path) => {
        setPath(path);
        const part = {
            id: 3,
            uid: path === "/demo" ? "saved" : null,
            categoryId: 1,
            amount: 100,
            comment: "",
        };
        seed({ transactions: [tx(1, { amount: -500 }), tx(2, { amount: 100, splits: [part] })] });
        const link = vi.spyOn(api, "linkRefund");
        await expect(useStore.getState().linkRefund(2, 1, undefined, part)).rejects.toThrow(
            "Select a saved split part",
        );
        expect(link).not.toHaveBeenCalled();
    },
);

it("retains sibling credits when moving a refund between hidden purchases and unlinking it", async () => {
    seed({ transactions: [tx(3, { amount: 100, refundOfId: 1 })] });
    useStore.setState({
        hiddenTx: [
            tx(1, { hidden: true, refundIds: [3, 4] }),
            tx(2, { hidden: true, refundIds: [5] }),
        ],
    });
    vi.spyOn(api, "linkRefund").mockResolvedValue({ refundOfId: 2, categoryId: 7 });
    vi.spyOn(api, "unlinkRefund").mockResolvedValue({ categoryId: null });
    await useStore.getState().linkRefund(3, 2);
    expect(useStore.getState().hiddenTx?.map((t) => t.refundIds)).toEqual([[4], [5, 3]]);
    await useStore.getState().unlinkRefund(3);
    expect(useStore.getState().hiddenTx?.map((t) => t.refundIds)).toEqual([[4], [5]]);
});

it.each([true, false])(
    "restores the hidden refund after failed deletion (reverse link: %s)",
    async (hasReverseLink) => {
        const credit = tx(3, {
            hidden: true,
            amount: 100,
            refundOfId: 1,
            refundPartId: "book",
            categoryId: 2,
        });
        seed({
            transactions: [
                tx(1, {
                    ...(hasReverseLink ? { refundIds: [3] } : {}),
                    splits: [
                        { id: 1, uid: "book", categoryId: 2, amount: -400, comment: "Book" },
                        { id: 2, uid: "food", categoryId: 3, amount: -600, comment: "Food" },
                    ],
                }),
            ],
        });
        useStore.setState({ hiddenTx: [credit] });
        vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));
        const deleting = useStore.getState().deleteTransaction(1);
        expect(useStore.getState().hiddenTx?.[0]?.refundOfId).toBeNull();
        expect(await deleting).toBe(false);
        expect(useStore.getState().hiddenTx).toEqual([credit]);
        expect(useStore.getState().snapshot?.transactions[0]?.refundIds).toEqual([3]);
    },
);

it("removes only transfers touching the deleted transaction", async () => {
    setPath("/demo");
    seed({
        transactions: [tx(1), tx(2), tx(3), tx(4)],
        transfers: [
            { id: "gone", outTxId: 1, inTxId: 2 },
            { id: "kept", outTxId: 3, inTxId: 4 },
        ],
    });
    expect(await useStore.getState().deleteTransaction(1)).toBe(true);
    expect(useStore.getState().snapshot?.transfers.map((t) => t.id)).toEqual(["kept"]);
    expect(await useStore.getState().deleteTransaction(1)).toBe(false);
});

it("does not restore deleted rows into a logged-out session", async () => {
    seed({ transactions: [tx(1)] });
    vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));
    const deleting = useStore.getState().deleteTransaction(1);
    useStore.getState().logout();
    await expect(deleting).resolves.toBe(false);
    expect(useStore.getState().snapshot).toBeNull();
    expect(useStore.getState().toast).toBeNull();
});

it("does not undo a newer ledger reload when an earlier deletion fails", async () => {
    seed({ transactions: [tx(1)] });
    let reject!: (error: Error) => void;
    vi.spyOn(api, "deleteTx").mockReturnValue(
        new Promise((_, fail) => {
            reject = fail;
        }),
    );
    const deleting = useStore.getState().deleteTransaction(1);
    const fresh = buildSnapshot({ transactions: [tx(2)] });
    vi.spyOn(api, "snapshot").mockResolvedValue(fresh);
    expect(await useStore.getState().load()).toBeNull();
    reject(new Error("offline"));
    expect(await deleting).toBe(false);
    expect(useStore.getState().snapshot?.transactions).toEqual(fresh.transactions);
});
