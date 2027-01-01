import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { resetStore, seed, setPath, tx } from "../test/render.js";

const state = useStore.getState;
const snapshot = () => state().snapshot!;

beforeEach(() => {
    resetStore();
    setPath("/demo");
    seed();
});
afterEach(() => {
    setPath("/");
    vi.restoreAllMocks();
});

it("blocks a demo reassignment that would collapse two legs of a transfer", async () => {
    const incoming = tx(4, { accountId: 2, transferId: "pair", hidden: true, amount: 1000 });
    seed({ accounts: [{}, {}], transactions: [tx(1, { transferId: "pair" }), tx(2)] });
    useStore.setState({ hiddenTx: [incoming] });
    await expect(state().deleteAccount(1, 2)).rejects.toThrow("Split transfers");
    expect(snapshot().accounts).toHaveLength(2);
    expect(state().hiddenTx).toEqual([incoming]);
    setPath("/app");
    const remove = vi.spyOn(api, "deleteAccount").mockRejectedValue(new Error("server conflict"));
    await expect(state().deleteAccount(1, 2)).rejects.toThrow("server conflict");
    expect(remove).toHaveBeenCalledWith(1, 2);
});

it("reassigns ordinary rows without confusing unlinked or unrelated transfers for a pair", async () => {
    const rows = [
        tx(1),
        tx(2, { accountId: 2 }),
        tx(3, { accountId: 2, transferId: "other" }),
        tx(4, { accountId: 3, transferId: "other" }),
    ];
    seed({ accounts: [{}, { offBudget: false }, {}], transactions: rows });
    await state().deleteAccount(1, 2);
    expect(snapshot().accounts.map((a) => a.id)).toEqual([2, 3]);
    expect(snapshot().transactions).toEqual([tx(1, { accountId: 2 }), ...rows.slice(1)]);
});

it("does not assign a null account to a row that arrives during account removal", async () => {
    setPath("/app");
    vi.spyOn(api, "deleteAccount").mockResolvedValue({});
    const removing = state().deleteAccount(1);
    seed({ transactions: [tx(5)] });
    await removing;
    expect(snapshot().transactions).toEqual([tx(5)]);
});
