import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { resetStore, seed, setPath, tx } from "./test/render.js";
import type { Transaction } from "./types.js";

beforeEach(() => {
    resetStore();
    setPath("/demo");
});

it.each([100, -100])("creates just the opposite demo leg for %i", async (amount) => {
    const original = tx(4, { accountId: 1, amount, comment: "Savings", categoryId: 2 });
    const snapshot = seed({ accounts: [{ id: 1 }, { id: 2 }], transactions: [original, tx(7)] });
    const id = await useStore.getState().convertToTransfer(4, 2);
    const after = useStore.getState().snapshot!;
    expect(after.transactions).toEqual([
        { ...original, transferId: id, categoryId: null },
        snapshot.transactions[1],
        {
            id: 8,
            accountId: 2,
            amount: -amount,
            date: original.date,
            description: "Transfer",
            bankCategory: "",
            categoryId: null,
            transferId: id,
            comment: "Savings",
            source: "transfer",
        },
    ]);
    expect(after.transfers).toEqual([
        {
            id,
            outTxId: amount > 0 ? 8 : 4,
            inTxId: amount > 0 ? 4 : 8,
            origin: "manual",
            note: "Savings",
        },
    ]);
    await expect(useStore.getState().convertToTransfer(4, 2)).rejects.toThrow();
    expect(useStore.getState().snapshot).toBe(after);
});

it.each<Partial<Transaction>>([
    { amount: 0 },
    { source: "adjustment" },
    { transferId: "existing" },
    { splits: [{ id: 1, categoryId: 2, amount: 100, comment: "" }] },
    { refundOfId: 9 },
    { refundIds: [9] },
])("rejects ineligible demo rows %j", async (patch) => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(1, { amount: 100, accountId: 1, ...patch })],
    });
    const before = useStore.getState().snapshot;
    await expect(useStore.getState().convertToTransfer(1, 2)).rejects.toThrow();
    expect(useStore.getState().snapshot).toBe(before);
});

it.each([
    [9, 2],
    [1, 1],
    [1, 9],
])("rejects unknown transaction or invalid account %i/%i", async (id, accountId) => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(1, { amount: 100, accountId: 1 })],
    });
    const before = useStore.getState().snapshot;
    await expect(useStore.getState().convertToTransfer(id, accountId)).rejects.toThrow();
    expect(useStore.getState().snapshot).toBe(before);
});

it("reloads only after the remote conversion succeeds", async () => {
    setPath("/transactions");
    const convert = vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "created" });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue();
    expect(await useStore.getState().convertToTransfer(5, 2)).toBe("created");
    expect(convert).toHaveBeenCalledExactlyOnceWith(5, 2);
    expect(load).toHaveBeenCalledOnce();
    load.mockClear();
    convert.mockRejectedValue(new Error("offline"));
    await expect(useStore.getState().convertToTransfer(5, 2)).rejects.toThrow("offline");
    expect(load).not.toHaveBeenCalled();
});
