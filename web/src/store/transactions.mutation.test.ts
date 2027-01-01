import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { resetStore, seed, setPath, tx } from "../test/render.js";

const state = useStore.getState;
const rows = () => state().snapshot!.transactions;
const parts = [
    { amount: -800, categoryId: 2, comment: "food" },
    { amount: -200, categoryId: 3, comment: "rent" },
];
const provisional = [
    { ...parts[0], id: "new-0" },
    { ...parts[1], id: "new-1" },
];
const saved = parts.map((part, i) => ({ ...part, id: 21 + i }));

beforeEach(() => {
    resetStore();
    setPath("/transactions");
    seed({ transactions: [tx(7), tx(9)] });
});
afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it("allocates consecutive demo ids and records only supplied card and currency values", async () => {
    setPath("/demo");
    const body = { accountId: 1, amount: -415, date: "2026-04-01" };
    await state().addTransaction(body);
    await state().addTransaction({ ...body, currency: "", card: "" });
    await state().addTransaction({ ...body, currency: "EUR", card: "4567" });
    expect(rows().map((row) => row.id)).toEqual([7, 9, 10, 11, 12]);
    expect(state().snapshot!.transactionsTotal).toBe(5);
    for (const row of rows().slice(2, 4)) {
        expect(row).not.toHaveProperty("currency");
        expect(row).not.toHaveProperty("card");
    }
    expect(rows()[4]).toMatchObject({ ...body, currency: "EUR", card: "4567" });
});

it("allows edits within tracking accounts but leaves real account moves to the server", async () => {
    setPath("/demo");
    seed({
        accounts: [{ id: 1 }, { id: 2, offBudget: true }, { id: 3, offBudget: true }],
        transactions: [
            tx(7, { accountId: 2 }),
            tx(9, { accountId: 2, amount: 400, refundOfId: 7 }),
        ],
    });
    await state().updateTransaction(9, { comment: "checked" });
    await state().updateTransaction(9, { accountId: 3 });
    expect(rows()[1]).toMatchObject({ comment: "checked", accountId: 3 });
    expect(state().toast).toBeNull();
    await state().updateTransaction(9, { accountId: 1 });
    expect(rows()[1]?.accountId).toBe(3);
    expect(state().toast?.title).toBe("Refunds cannot cross the budget boundary");
    setPath("/transactions");
    const patch = vi.spyOn(api, "patchTx").mockRejectedValue(new Error("boundary"));
    const moving = state().updateTransaction(9, { accountId: 1 });
    expect(rows()[1]?.accountId).toBe(1);
    await moving;
    expect(patch).toHaveBeenCalledWith(9, { accountId: 1 });
    expect(rows()[1]?.accountId).toBe(3);
    expect(state().toast?.content).toBe("Error: boundary");
});

it("silently ignores an edit to a row no longer present in a complete ledger", async () => {
    const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
    await state().updateTransaction(8, { amount: -300 });
    expect(rows()).toEqual([tx(7), tx(9)]);
    expect(state().toast).toBeNull();
    expect(patch).not.toHaveBeenCalled();
});

it("restores the original order and refund categories after a rejected purchase edit", async () => {
    const before = [tx(7), tx(8, { refundOfId: 7, amount: 220 }), tx(9)];
    seed({ transactions: before });
    vi.spyOn(api, "patchTx").mockRejectedValue(new Error("conflict"));
    const edit = state().updateTransaction(7, { date: "2026-04-01", amount: -380, categoryId: 3 });
    expect(rows()).toMatchObject([
        { id: 8, categoryId: 3 },
        { id: 9, categoryId: 2 },
        { id: 7, amount: -380, categoryId: 3 },
    ]);
    await edit;
    expect(rows()).toEqual(before);
    expect(state().toast?.theme).toBe("danger");
});

it("keeps field ownership across three overlapping saves on one transaction", async () => {
    vi.spyOn(api, "patchTx")
        .mockResolvedValueOnce({})
        .mockRejectedValueOnce(new Error("conflict"))
        .mockResolvedValueOnce({});
    const first = state().updateTransaction(7, { amount: -400, comment: "first" });
    const second = state().updateTransaction(7, { amount: -500, comment: "second" });
    await first;
    const third = state().updateTransaction(7, { comment: "third" });
    await Promise.all([second, third]);
    expect(rows()).toEqual([tx(7, { amount: -400, comment: "third" }), tx(9)]);
});

it("ignores missing split targets and keeps provisional splits local in demo", async () => {
    const replace = vi.spyOn(api, "replaceTxSplits").mockResolvedValue({ splits: saved });
    await expect(state().replaceTransactionSplits(8, parts)).resolves.toBeUndefined();
    setPath("/demo");
    await expect(state().replaceTransactionSplits(9, parts)).resolves.toEqual(provisional);
    expect(rows()).toEqual([tx(7), { ...tx(9), categoryId: null, splits: provisional }]);
    expect(replace).not.toHaveBeenCalled();
});

it("publishes temporary parts on just the selected row then adopts persisted ids", async () => {
    vi.spyOn(api, "replaceTxSplits").mockResolvedValue({ splits: saved });
    const editing = state().replaceTransactionSplits(9, parts);
    expect(rows()).toEqual([tx(7), { ...tx(9), categoryId: null, splits: provisional }]);
    await expect(editing).resolves.toEqual(saved);
    expect(rows()).toEqual([tx(7), tx(9, { categoryId: null, splits: saved })]);
});

it("rolls back only the selected split and category on failure", async () => {
    vi.spyOn(api, "replaceTxSplits").mockRejectedValue(new Error("refused"));
    const editing = state().replaceTransactionSplits(9, parts);
    expect(rows()[1]?.categoryId).toBeNull();
    await expect(editing).rejects.toThrow("refused");
    expect(rows()).toEqual([tx(7), tx(9, { splits: [] })]);
});

it.each(["success", "failure"])("keeps pending splits through an older %s", async (result) => {
    const replace = vi.spyOn(api, "replaceTxSplits");
    if (result === "success") replace.mockResolvedValueOnce({ splits: saved });
    else replace.mockRejectedValueOnce(new Error("conflict"));
    const edited = parts.map((part) => ({ ...part, comment: "revised" }));
    const confirmed = saved.map((part) => ({ ...part, comment: "revised" }));
    let confirm!: () => void;
    replace.mockReturnValueOnce(
        new Promise((resolve) => {
            confirm = () => resolve({ splits: confirmed });
        }),
    );
    const older = state().replaceTransactionSplits(9, parts);
    const newer = state().replaceTransactionSplits(9, edited);
    if (result === "success") await expect(older).resolves.toEqual(saved);
    else await expect(older).rejects.toThrow("conflict");
    expect(rows()[1]).toMatchObject({ categoryId: null, splits: edited });
    confirm();
    await newer;
    expect(rows()[1]).toMatchObject({ categoryId: null, splits: confirmed });
});

it("does not reload a new session when a split refund finishes after logout", async () => {
    const reload = vi.spyOn(api, "snapshot").mockRejectedValue(new Error("unexpected reload"));
    const part = { id: 8, uid: "credit", categoryId: 2, amount: 240, comment: "" };
    seed({ transactions: [tx(1), tx(2, { amount: 240, splits: [part] })] });
    vi.spyOn(api, "linkRefund").mockImplementation(async () => {
        state().logout();
        return { refundOfId: 1, categoryId: 2 };
    });
    await state().linkRefund(2, 1, undefined, part);
    expect(reload).not.toHaveBeenCalled();
    expect(state().snapshot).toBeNull();
});
