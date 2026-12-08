import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/transactions");
});

it("finishes the active older-page fill after a preserving snapshot read fails", async () => {
    const latest = tx(2);
    const older = tx(1);
    vi.spyOn(api, "snapshot")
        .mockResolvedValueOnce(buildSnapshot({ transactions: [latest], transactionsTotal: 2 }))
        .mockRejectedValueOnce(new Error("offline"));
    let finishPage!: () => void;
    vi.spyOn(api, "transactions").mockReturnValue(
        new Promise((resolve) => {
            finishPage = () => resolve({ rows: [older], total: 2 });
        }),
    );
    vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "created" });
    await useStore.getState().load();
    expect(useStore.getState().txProgress).toEqual({ loaded: 1, total: 2 });
    expect(await useStore.getState().convertToTransfer(2, 2)).toEqual({
        transferId: "created",
        refreshError: "Error: offline",
    });
    finishPage();
    await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
    expect(useStore.getState().snapshot!.transactions).toEqual([older, latest]);
    expect(useStore.getState().error).toBeNull();
});

it("preserves hidden rows through failed refresh and refreshes the complete cache on retry", async () => {
    const before = seed({ transactions: [tx(1)] });
    const hidden = { ...tx(9), hidden: true };
    const newerHidden = { ...tx(10), hidden: true };
    useStore.setState({ hiddenTx: [hidden] });
    vi.spyOn(api, "snapshot").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(before);
    const readHidden = vi
        .spyOn(api, "hiddenTx")
        .mockResolvedValue({ rows: [hidden, newerHidden], total: 2 });
    await expect(useStore.getState().load({ preserveView: true })).resolves.toBe("Error: offline");
    expect(useStore.getState().hiddenTx).toEqual([hidden]);
    expect(readHidden).not.toHaveBeenCalled();
    await expect(useStore.getState().load({ preserveView: true })).resolves.toBeNull();
    await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual([hidden, newerHidden]));
});

it("keeps only the latest preserving snapshot request", async () => {
    seed({ transactions: [tx(1)] });
    let finishFirst!: () => void;
    vi.spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishFirst = () => resolve(buildSnapshot({ transactions: [tx(2)] }));
            }),
        )
        .mockResolvedValue(buildSnapshot({ transactions: [tx(3)] }));
    const first = useStore.getState().load({ preserveView: true });
    await useStore.getState().load({ preserveView: true });
    finishFirst();
    expect(await first).toBe("Transaction list changed during refresh. Please retry.");
    expect(useStore.getState().snapshot!.transactions).toEqual([tx(3)]);
});

it("applies a saved comment after conversion without a second fallible snapshot read", async () => {
    const original = tx(1);
    seed({ transactions: [original] });
    let finish!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({ transferId: "created" });
        }),
    );
    const linked = { ...original, transferId: "created", categoryId: null };
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(buildSnapshot({ transactions: [linked] }))
        .mockRejectedValue(new Error("unnecessary read failed"));
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    const edit = useStore.getState().updateTransaction(1, { comment: "Saved comment" });
    finish();
    await conversion;
    await edit;
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().error).toBeNull();
    expect(useStore.getState().snapshot!.transactions).toEqual([
        { ...linked, comment: "Saved comment" },
    ]);
});

it("reconciles a confirmed date edit in canonical order after a snapshot replacement", async () => {
    const original = tx(1, { date: "2026-01-01" });
    const other = tx(2, { date: "2026-02-01" });
    const before = seed({ transactions: [original, other] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    const read = vi.spyOn(api, "snapshot").mockResolvedValue(before);
    const edit = useStore.getState().updateTransaction(1, { date: "2026-03-01" });
    await useStore.getState().load();
    finish();
    await edit;
    expect(useStore.getState().snapshot!.transactions).toEqual([
        other,
        { ...original, date: "2026-03-01" },
    ]);
    expect(read).toHaveBeenCalledOnce();
});

it("reconciles a confirmed category edit and its refund after snapshot replacement", async () => {
    const original = tx(1, { categoryId: 2, refundIds: [2] });
    const refund = tx(2, { categoryId: 2, refundOfId: 1 });
    const other = tx(3, { categoryId: 2 });
    const before = seed({ transactions: [original, refund, other] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    vi.spyOn(api, "snapshot").mockResolvedValue(before);
    const edit = useStore.getState().updateTransaction(1, { categoryId: 3 });
    await useStore.getState().load();
    finish();
    await edit;
    expect(useStore.getState().snapshot!.transactions).toEqual([
        { ...original, categoryId: 3 },
        { ...refund, categoryId: 3 },
        other,
    ]);
});
