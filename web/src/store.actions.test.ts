import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { resetStore, seed, setPath, tx } from "./test/render.js";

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
