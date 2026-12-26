import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import * as kernel from "./engine/kernel.js";
import { enqueueRefund } from "./engine/refunds.js";
import { useStore } from "./store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "./test/render.js";

const purchase = tx(1, { amount: -500, description: "Cafe", categoryId: 2 });
const credit = tx(2, { amount: 100, description: "Cafe refund", categoryId: 1 });

beforeEach(() => {
    resetStore();
    setPath("/transactions");
    seed({ transactions: [purchase, credit] });
});

afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it.each([
    { amount: 0 },
    { amount: -100 },
    { transferId: "paired" },
    { splits: [{ id: 8, categoryId: 1, amount: 100, comment: "" }] },
])("does not offer demo purchases for an ineligible credit: %j", async (patch) => {
    setPath("/demo");
    seed({ transactions: [purchase, { ...credit, ...patch }] });
    // Reject locally before serializing the entire ledger into the WASM kernel.
    const utility = vi.spyOn(kernel, "utility");
    await expect(useStore.getState().refundSuggestions(2, true)).resolves.toEqual([]);
    expect(utility).not.toHaveBeenCalled();
});

it("does not match empty merchant keys but keeps an exact amount match", async () => {
    setPath("/demo");
    seed({
        transactions: [
            { ...purchase, description: "123" },
            { ...credit, description: "REFUND 456" },
            tx(3, { amount: -100, description: "Shop" }),
        ],
    });
    const store = useStore.getState();
    expect((await store.refundSuggestions(2)).map((row) => row.id)).toEqual([3]);
    expect((await store.refundSuggestions(2, true)).map((row) => row.id)).toEqual([3, 1]);
});

it("keeps successive refund edits serialized even after the first request settles", async () => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
        release = resolve;
    });
    const link = vi.spyOn(api, "linkRefund").mockResolvedValue({ refundOfId: 1, categoryId: 2 });
    const unlink = vi.spyOn(api, "unlinkRefund").mockImplementation(async () => {
        await pending;
        return { categoryId: null };
    });
    const store = useStore.getState();
    const first = store.linkRefund(2, 1);
    const second = store.unlinkRefund(2);
    await first;
    await vi.waitFor(() => expect(unlink).toHaveBeenCalledOnce());
    const third = store.linkRefund(2, 1);
    await new Promise((resolve) => setTimeout(resolve, 0));
    const callsBeforeRelease = link.mock.calls.length;
    release();
    await Promise.all([second, third]);
    expect(callsBeforeRelease).toBe(1);
    expect(link).toHaveBeenCalledTimes(2);
    expect(useStore.getState().snapshot?.transactions[1]?.refundOfId).toBe(1);
});

it.each(["link", "unlink"])(
    "drops pending and queued %s edits after replacing the ledger",
    async (action) => {
        let finish!: (value: { refundOfId: number; categoryId: number }) => void;
        const pending = new Promise<{ refundOfId: number; categoryId: number }>((resolve) => {
            finish = resolve;
        });
        const link = vi.spyOn(api, "linkRefund").mockReturnValue(pending);
        const unlink = vi.spyOn(api, "unlinkRefund").mockReturnValue(pending);
        const store = useStore.getState();
        const first = action === "link" ? store.linkRefund(2, 1) : store.unlinkRefund(2);
        await vi.waitFor(() => expect(action === "link" ? link : unlink).toHaveBeenCalledOnce());
        const queued = [store.linkRefund(2, 1), store.unlinkRefund(2)];
        const fresh = buildSnapshot({ transactions: [purchase, { ...credit, categoryId: 3 }] });
        vi.spyOn(api, "snapshot").mockResolvedValue(fresh);
        expect(await store.load()).toBeNull();
        finish({ refundOfId: 1, categoryId: 2 });
        await Promise.all([first, ...queued]);
        expect(link).toHaveBeenCalledTimes(action === "link" ? 1 : 0);
        expect(unlink).toHaveBeenCalledTimes(action === "unlink" ? 1 : 0);
        expect(useStore.getState().snapshot?.transactions).toEqual(fresh.transactions);
    },
);

it.each(["logout", "reset"])("does not block the same refund id after %s", async (action) => {
    let finish!: (value: { categoryId: null }) => void;
    const old = new Promise<{ categoryId: null }>((resolve) => {
        finish = resolve;
    });
    const unlink = vi
        .spyOn(api, "unlinkRefund")
        .mockReturnValueOnce(old)
        .mockResolvedValue({ categoryId: null });
    const first = useStore.getState().unlinkRefund(2);
    await vi.waitFor(() => expect(unlink).toHaveBeenCalledOnce());
    if (action === "logout") useStore.getState().logout();
    else resetStore();
    seed({ transactions: [purchase, credit] });
    const second = useStore.getState().unlinkRefund(2);
    await new Promise((resolve) => setTimeout(resolve, 0));
    const started = unlink.mock.calls.length;
    finish({ categoryId: null });
    await Promise.all([first, second]);
    expect(started).toBe(2);
});

it("leaves linked categories intact when editing only a purchase comment", async () => {
    seed({ transactions: [purchase, { ...credit, refundOfId: 1, categoryId: 2 }] });
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    await useStore.getState().updateTransaction(1, { comment: "note" });
    expect(useStore.getState().snapshot?.transactions[1]?.categoryId).toBe(2);
});

it("does not clear a newly arrived refund when a purchase recategorization fails", async () => {
    const store = useStore.getState();
    vi.spyOn(api, "patchTx").mockRejectedValue(new Error("offline"));
    const updating = store.updateTransaction(1, { categoryId: 3 });
    const snapshot = useStore.getState().snapshot!;
    const arriving = tx(3, { amount: 50, categoryId: 2, refundOfId: 1 });
    useStore.setState({
        snapshot: { ...snapshot, transactions: [...snapshot.transactions, arriving] },
    });
    await updating;
    expect(useStore.getState().snapshot?.transactions.find((t) => t.id === 3)).toEqual(arriving);
});

it("keeps unloaded refund ids and leaves unrelated rows alone when deletion fails", async () => {
    seed({ transactions: [{ ...purchase, refundIds: [99] }, credit] });
    vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));
    expect(await useStore.getState().deleteTransaction(1)).toBe(false);
    expect(useStore.getState().snapshot?.transactions).toEqual([
        { ...purchase, refundIds: [99] },
        credit,
    ]);
});

it("releases a failed refund queue without dropping its successor or unrelated requests", async () => {
    const other = Promise.resolve();
    const pending = new Map([[3, other]]);
    const failed = enqueueRefund(pending, 2, async () => {
        throw new Error("offline");
    });
    let release!: () => void;
    const wait = new Promise<void>((resolve) => {
        release = resolve;
    });
    const retry = enqueueRefund(pending, 2, () => wait);
    await expect(failed).rejects.toThrow("offline");
    expect(pending.get(2)).toBe(retry);
    release();
    await retry;
    expect(pending.has(2)).toBe(false);
    expect(pending.get(3)).toBe(other);
    await expect(
        enqueueRefund(pending, 2, async () => {
            throw new Error("again");
        }),
    ).rejects.toThrow("again");
    expect(pending.has(2)).toBe(false);
});

it.each([
    { amount: 0 },
    { amount: -1 },
    { transferId: "paired" },
    { splits: [{ id: 8, categoryId: 1, amount: 100, comment: "" }] },
])("rechecks the credit before saving a demo link: %j", async (patch) => {
    setPath("/demo");
    const before = seed({ transactions: [purchase, { ...credit, ...patch }] });
    await expect(useStore.getState().linkRefund(2, 1)).rejects.toThrow(/eligible/);
    expect(useStore.getState().snapshot?.transactions).toEqual(before.transactions);
});

it("selects the requested demo purchase, ignoring the first row and later purchases", async () => {
    setPath("/demo");
    seed({
        transactions: [
            tx(10, { amount: -100, categoryId: 1, date: "2026-03-06" }),
            credit,
            purchase,
        ],
    });
    const store = useStore.getState();
    await expect(store.linkRefund(2, 10)).rejects.toThrow(/eligible/);
    await expect(store.linkRefund(2, 12)).rejects.toThrow(/Purchase no longer exists/);
    await expect(store.linkRefund(13, 1)).rejects.toThrow(/Refund transaction no longer exists/);
    await store.linkRefund(2, 1);
    expect(useStore.getState().snapshot?.transactions[1]).toMatchObject({
        refundOfId: 1,
        categoryId: 2,
    });
});

it("preserves hidden sibling ids during deletion and restores only the removed link", async () => {
    seed({ transactions: [{ ...credit, refundOfId: 1 }] });
    useStore.setState({ hiddenTx: [{ ...purchase, hidden: true, refundIds: [2, 4] }] });
    vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));
    const deleting = useStore.getState().deleteTransaction(2);
    expect(useStore.getState().hiddenTx?.[0]?.refundIds).toEqual([4]);
    expect(await deleting).toBe(false);
    expect(useStore.getState().hiddenTx?.[0]?.refundIds).toEqual([4, 2]);
});

it("does not steal a credit reassigned during a rejected deletion", async () => {
    seed({ transactions: [{ ...purchase, refundIds: [2] }, { ...credit, refundOfId: 1 }, tx(3)] });
    vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));
    const deleting = useStore.getState().deleteTransaction(1);
    const snapshot = useStore.getState().snapshot!;
    useStore.setState({
        snapshot: {
            ...snapshot,
            transactions: [{ ...credit, refundOfId: 3 }, tx(3, { refundIds: [2] })],
        },
    });
    expect(await deleting).toBe(false);
    const rows = useStore.getState().snapshot!.transactions;
    expect(rows.find((t) => t.id === 1)?.refundIds).toEqual([]);
    expect(rows.find((t) => t.id === 2)?.refundOfId).toBe(3);
});

it("disallows moving a linked refund across the budget boundary but allows ordinary income", async () => {
    setPath("/demo");
    seed({
        accounts: [{ id: 1 }, { id: 2, offBudget: true }],
        transactions: [purchase, { ...credit, refundOfId: 1 }, tx(3, { amount: 50 })],
    });
    const store = useStore.getState();
    await store.updateTransaction(2, { accountId: 2 });
    expect(useStore.getState().toast?.title).toBe("Refunds cannot cross the budget boundary");
    await store.updateTransaction(3, { accountId: 2 });
    const rows = useStore.getState().snapshot!.transactions;
    expect(rows.find((t) => t.id === 2)?.accountId).toBe(1);
    expect(rows.find((t) => t.id === 3)?.accountId).toBe(2);
});

it("rejects converting a linked credit to a demo transfer", async () => {
    setPath("/demo");
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [purchase, { ...credit, refundOfId: 1 }],
    });
    await expect(useStore.getState().convertToTransfer(2, 2)).rejects.toThrow(
        "cannot become a transfer",
    );
});

it("excludes non-purchases and reserves only other credits when editing the current refund", async () => {
    setPath("/demo");
    seed({
        transactions: [
            { ...purchase, refundIds: [2, 3] },
            { ...credit, refundOfId: 1 },
            tx(3, { amount: 400, refundOfId: 1 }),
            tx(4, { amount: 0 }),
            tx(5, { amount: 100 }),
            tx(6, { amount: -100, transferId: "paired" }),
        ],
    });
    const store = useStore.getState();
    expect((await store.refundSuggestions(2, true)).map((row) => row.id)).toEqual([1]);
    await store.linkRefund(2, 1);
    for (const id of [4, 5, 6]) {
        await expect(store.linkRefund(2, id)).rejects.toThrow(/eligible/);
    }
    expect(useStore.getState().snapshot?.transactions[1]?.refundOfId).toBe(1);
});
