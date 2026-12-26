import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "./test/render.js";
import type { Transaction, TransferReview } from "./types.js";

beforeEach(() => {
    resetStore();
    setPath("/demo");
});

it.each([100, -100])("creates just the opposite demo leg for %i", async (amount) => {
    const original = tx(4, { accountId: 1, amount, comment: "Savings", categoryId: 2 });
    const snapshot = seed({ accounts: [{ id: 1 }, { id: 2 }], transactions: [original, tx(7)] });
    const { transferId: id } = await useStore.getState().convertToTransfer(4, 2);
    const after = useStore.getState().snapshot!;
    expect(after.transactions).toEqual([
        { ...original, transferId: id, categoryId: null },
        snapshot.transactions[1],
        {
            id: 8,
            accountId: 2,
            amount: -amount,
            currency: "RUB",
            baseAmount: -amount,
            accountAmount: -amount,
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
            outCategoryId: amount > 0 ? null : 2,
            inCategoryId: amount > 0 ? 2 : null,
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
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    expect(await useStore.getState().convertToTransfer(5, 2)).toEqual({
        transferId: "created",
        refreshError: null,
    });
    expect(convert).toHaveBeenCalledExactlyOnceWith(5, 2, undefined);
    expect(load).toHaveBeenCalledOnce();
    load.mockClear();
    convert.mockRejectedValue(new Error("offline"));
    await expect(useStore.getState().convertToTransfer(5, 2)).rejects.toThrow("offline");
    expect(load).not.toHaveBeenCalled();
});

it("waits for pending amount edits before converting", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1, { amount: 100 })] });
    let complete!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            complete = () => resolve({});
        }),
    );
    const convert = vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "created" });
    vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    const edit = useStore.getState().updateTransaction(1, { amount: 200 });
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledExactlyOnceWith(1, { amount: 200 }));
    expect(convert).not.toHaveBeenCalled();
    complete();
    await edit;
    expect(await conversion).toEqual({ transferId: "created", refreshError: null });
    expect(convert).toHaveBeenCalledExactlyOnceWith(1, 2, undefined);
});

it("does not convert when the pending edit fails", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1, { amount: 100 })] });
    let fail!: (error: Error) => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((_, reject) => {
            fail = reject;
        }),
    );
    const convert = vi.spyOn(api, "convertToTransfer");
    const edit = useStore.getState().updateTransaction(1, { amount: 200 });
    const conversion = useStore.getState().convertToTransfer(1, 2);
    const rejected = expect(conversion).rejects.toThrow("offline");
    await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalled());
    fail(new Error("offline"));
    await edit;
    await rejected;
    expect(convert).not.toHaveBeenCalled();
    expect(useStore.getState().snapshot!.transactions[0]!.amount).toBe(100);
});

it("does not send a queued conversion after a session change", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1)] });
    let complete!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            complete = () => resolve({});
        }),
    );
    const convert = vi.spyOn(api, "convertToTransfer");
    const edit = useStore.getState().updateTransaction(1, { amount: 200 });
    const conversion = useStore.getState().convertToTransfer(1, 2);
    const rejected = expect(conversion).rejects.toThrow("session changed");
    await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalled());
    useStore.getState().logout();
    complete();
    await edit;
    await rejected;
    expect(convert).not.toHaveBeenCalled();
});

it("does not reload a different session after conversion finishes", async () => {
    setPath("/transactions");
    let complete!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            complete = () => resolve({ transferId: "created" });
        }),
    );
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    const conversion = useStore.getState().convertToTransfer(1, 2);
    const rejected = expect(conversion).rejects.toThrow("session changed");
    await vi.waitFor(() => expect(convert).toHaveBeenCalled());
    useStore.getState().logout();
    complete();
    await rejected;
    expect(load).not.toHaveBeenCalled();
});

it("keeps hidden demo IDs distinct and restores hidden rows without losing data", async () => {
    seed({ accounts: [{ id: 1 }, { id: 2 }], transactions: [tx(4), tx(5)] });
    useStore.getState().hideTx(5);
    await useStore.getState().convertToTransfer(4, 2);
    expect(useStore.getState().snapshot!.transactions.map((t) => t.id)).toEqual([4, 6]);
    useStore.getState().unhideTx(5);
    expect(useStore.getState().snapshot!.transactions.map((t) => t.id)).toEqual([4, 5, 6]);
    expect(useStore.getState().hiddenTx).toEqual([]);
});

it("keeps older converted demo transactions in date order", async () => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(1, { date: "2026-03-01" }), tx(2, { date: "2026-03-10" })],
    });
    await useStore.getState().convertToTransfer(1, 2);
    expect(useStore.getState().snapshot!.transactions.map((t) => t.id)).toEqual([1, 3, 2]);
});

it("serializes edits submitted after conversion starts", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1, { amount: 100 })] });
    let saveFirst!: () => void;
    let convertFirst!: () => void;
    const patch = vi
        .spyOn(api, "patchTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                saveFirst = () => resolve({});
            }),
        )
        .mockRejectedValueOnce(new Error("split the transfer before changing its amount"));
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            convertFirst = () => resolve({ transferId: "created" });
        }),
    );
    vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    const first = useStore.getState().updateTransaction(1, { amount: 200 });
    const conversion = useStore.getState().convertToTransfer(1, 2);
    const later = useStore.getState().updateTransaction(1, { amount: 300 });
    expect(patch).toHaveBeenCalledTimes(1);
    expect(convert).not.toHaveBeenCalled();
    saveFirst();
    await first;
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    expect(patch).toHaveBeenCalledTimes(1);
    convertFirst();
    await conversion;
    await later;
    expect(patch).toHaveBeenNthCalledWith(2, 1, { amount: 300 });
    expect(useStore.getState().snapshot!.transactions[0]!.amount).toBe(200);
    expect(useStore.getState().toast?.content).toContain("split the transfer");
});

it.each([false, true])(
    "reconciles queued edits across a real conversion reload (failure=%s)",
    async (failure) => {
        setPath("/transactions");
        const original = tx(1, { amount: 100, comment: "before" });
        seed({ transactions: [original] });
        let saved = { ...original, transferId: "created" };
        const snapshot = vi
            .spyOn(api, "snapshot")
            .mockImplementation(async () => buildSnapshot({ transactions: [saved] }));
        let finish!: () => void;
        const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({ transferId: "created" });
            }),
        );
        vi.spyOn(api, "patchTx").mockImplementation(async () => {
            expect(snapshot).toHaveBeenCalledOnce();
            if (failure) throw new Error("edit rejected");
            saved = { ...saved, comment: "saved comment" };
            return {};
        });
        const conversion = useStore.getState().convertToTransfer(1, 2);
        await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
        const edit = useStore.getState().updateTransaction(1, { comment: "saved comment" });
        finish();
        await conversion;
        await edit;
        expect(useStore.getState().snapshot!.transactions[0]).toEqual(saved);
        expect(snapshot).toHaveBeenCalledOnce();
        if (failure) expect(useStore.getState().toast?.content).toBe("Error: edit rejected");
        else expect(useStore.getState().toast?.title).not.toBe("Failed to update transaction");
    },
);

it("does not reload a new session when an older edit succeeds", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1)] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    const snapshot = vi
        .spyOn(api, "snapshot")
        .mockResolvedValue(buildSnapshot({ transactions: [tx(1, { comment: "New session" })] }));
    const edit = useStore.getState().updateTransaction(1, { comment: "old session" });
    useStore.getState().logout();
    await useStore.getState().load();
    finish();
    await edit;
    expect(snapshot).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot!.transactions[0]!.comment).toBe("New session");
});

it.each(["logout", "same-account-login", "token-replaced"])(
    "never dispatches a queued edit after %s",
    async (change) => {
        setPath("/transactions");
        localStorage.setItem("monori_token", "original-session");
        const user = { id: 1, email: "same@example.com" };
        useStore.setState({ user });
        seed({ transactions: [tx(1)] });
        let complete!: () => void;
        const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
            new Promise((resolve) => {
                complete = () => resolve({ transferId: "created" });
            }),
        );
        const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
        const conversion = useStore.getState().convertToTransfer(1, 2);
        const rejected = expect(conversion).rejects.toThrow("session changed");
        await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
        const edit = useStore.getState().updateTransaction(1, { comment: "stale edit" });
        if (change === "token-replaced") localStorage.setItem("monori_token", "another-token");
        else {
            useStore.getState().logout();
            if (change === "same-account-login") {
                vi.spyOn(api, "authLogin").mockResolvedValue({ access_token: "new-session" });
                vi.spyOn(api, "authMe").mockResolvedValue(user);
                await useStore.getState().login(user.email, "password");
                expect(useStore.getState().user?.id).toBe(1);
            }
        }
        complete();
        await rejected;
        await edit;
        expect(patch).not.toHaveBeenCalled();
    },
);

it.each([100, -100])(
    "restores the original category after splitting a converted %i demo row",
    async (amount) => {
        const original = tx(1, { amount, categoryId: 2, accountId: 1 });
        const unrelated = tx(9, { amount: -50, categoryId: 3 });
        seed({ accounts: [{ id: 1 }, { id: 2 }], transactions: [original, unrelated] });
        const { transferId: id } = await useStore.getState().convertToTransfer(1, 2);
        expect(
            useStore.getState().snapshot!.transactions.find((t) => t.id === 1)?.categoryId,
        ).toBeNull();
        await useStore.getState().splitTransfer(id);
        const after = useStore.getState().snapshot!;
        expect(after.transactions.find((t) => t.id === 1)).toEqual(original);
        expect(after.transactions.find((t) => t.id === 9)).toEqual(unrelated);
        expect(after.transactions.find((t) => t.id === 10)).toMatchObject({
            categoryId: null,
            transferId: null,
            amount: -amount,
        });
        expect(after.transfers).toEqual([]);
    },
);

it("rejects the selected demo account if it was archived before conversion", async () => {
    seed({
        accounts: [{ id: 1 }, { id: 2, archived: false }],
        transactions: [tx(1, { accountId: 1 })],
    });
    await useStore.getState().patchAccount(2, { archived: true });
    const before = useStore.getState().snapshot;
    await expect(useStore.getState().convertToTransfer(1, 2)).rejects.toThrow();
    expect(useStore.getState().snapshot).toBe(before);
});

it.each([undefined, 20])("increments the demo transaction total from %s", async (total) => {
    const snapshot = buildSnapshot({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(1), tx(2)],
    });
    if (total !== undefined) snapshot.transactionsTotal = total;
    useStore.setState({ snapshot });
    await useStore.getState().convertToTransfer(1, 2);
    expect(useStore.getState().snapshot!.transactionsTotal).toBe((total ?? 2) + 1);
    expect(useStore.getState().snapshot!.transactions).toHaveLength(3);
});

it("preserves unrelated rows' order when converting transaction 11 in a fresh demo", async () => {
    setPath("/demo/transactions");
    await useStore.getState().load();
    const before = useStore.getState().snapshot!;
    const selected = before.transactions.find((t) => t.id === 11)!;
    const otherAccount = before.accounts.find((a) => a.id !== selected.accountId)!;
    const unaffectedIds = before.transactions.filter((t) => t.id !== 11).map((t) => t.id);
    await useStore.getState().convertToTransfer(11, otherAccount.id);
    const remaining = useStore
        .getState()
        .snapshot!.transactions.filter((t) => unaffectedIds.includes(t.id));
    expect(remaining.map((t) => t.id)).toEqual(unaffectedIds);
});

it("reports a committed conversion separately from a failed snapshot refresh", async () => {
    setPath("/transactions");
    const before = seed({ transactions: [tx(1)] });
    const convert = vi
        .spyOn(api, "convertToTransfer")
        .mockResolvedValue({ transferId: "committed" });
    vi.spyOn(api, "snapshot").mockRejectedValue(new Error("refresh offline"));
    const result = await useStore.getState().convertToTransfer(1, 2);
    expect(result).toEqual({ transferId: "committed", refreshError: "Error: refresh offline" });
    expect(convert).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot?.transactions).toEqual(before.transactions);
});

it("restores categories from the selected transfer when several demo transfers exist", async () => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [tx(1, { categoryId: 2 }), tx(9, { categoryId: 3 })],
    });
    const { transferId: retainedId } = await useStore.getState().convertToTransfer(9, 2);
    const retained = useStore
        .getState()
        .snapshot!.transactions.filter((t) => t.transferId === retainedId);
    const { transferId } = await useStore.getState().convertToTransfer(1, 2);
    await useStore.getState().splitTransfer(transferId);
    const after = useStore.getState().snapshot!;
    expect(after.transactions.find((t) => t.id === 1)?.categoryId).toBe(2);
    expect(after.transactions.filter((t) => t.transferId === retainedId)).toEqual(retained);
    expect(after.transfers.map((t) => t.id)).toEqual([retainedId]);
});

it("splits legacy demo legs even when transfer metadata is unavailable", async () => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [
            tx(0, { categoryId: 5 }),
            tx(1, { transferId: "legacy", categoryId: 2, amount: -100, accountId: 1 }),
            tx(2, { transferId: "legacy", categoryId: 3, amount: 100, accountId: 2 }),
            tx(3, { transferId: "other", amount: -100, categoryId: null }),
            tx(4, { transferId: "other", amount: 100, categoryId: null }),
        ],
        transfers: [{ id: "other", outTxId: 3, inTxId: 4 }],
    });
    await useStore.getState().splitTransfer("legacy");
    expect(
        useStore.getState().snapshot!.transactions.map((t) => [t.transferId, t.categoryId]),
    ).toEqual([
        [null, 5],
        [null, 2],
        [null, 3],
        ["other", null],
        ["other", null],
    ]);
    expect(useStore.getState().snapshot!.transfers.map((t) => t.id)).toEqual(["other"]);
});

it("keeps existing categories when a legacy demo transfer has no saved categories", async () => {
    seed({
        transactions: [
            tx(1, { transferId: "legacy", categoryId: 2 }),
            tx(2, { transferId: "legacy", categoryId: 3 }),
        ],
        transfers: [{ id: "legacy", outTxId: 1, inTxId: 2 }],
    });
    await useStore.getState().splitTransfer("legacy");
    expect(useStore.getState().snapshot!.transactions.map((t) => t.categoryId)).toEqual([2, 3]);
});

it("restores known categories including null and preserves an unmapped legacy leg", async () => {
    seed({
        transactions: [
            tx(1, { transferId: "legacy", categoryId: 3 }),
            tx(2, { transferId: "legacy", categoryId: 3 }),
            tx(4, { transferId: "legacy", categoryId: 3 }),
        ],
        transfers: [{ id: "legacy", outTxId: 1, inTxId: 2, outCategoryId: null, inCategoryId: 2 }],
    });
    await useStore.getState().splitTransfer("legacy");
    expect(
        useStore.getState().snapshot!.transactions.map((t) => [t.transferId, t.categoryId]),
    ).toEqual([
        [null, null],
        [null, 2],
        [null, 3],
    ]);
});

it("reconciles a hide queued behind the conversion snapshot", async () => {
    setPath("/transactions");
    const original = tx(1);
    seed({ transactions: [original] });
    let finish!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({ transferId: "created" });
        }),
    );
    let hidden = false;
    vi.spyOn(api, "snapshot").mockImplementation(async () =>
        buildSnapshot({
            transactions: hidden ? [] : [{ ...original, transferId: "created" }],
        }),
    );
    vi.spyOn(api, "patchTx").mockImplementation(async () => {
        hidden = true;
        return {};
    });
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(1);
    finish();
    await conversion;
    await vi.waitFor(() => expect(useStore.getState().snapshot!.transactions).toEqual([]));
    expect(hidden).toBe(true);
});

it("reports a discarded conversion snapshot as requiring refresh", async () => {
    setPath("/transactions");
    const before = seed({ transactions: [tx(1), tx(2)], transactionsTotal: 3 });
    useStore.setState({
        snapshot: { ...before, transactionsTotal: 3 },
        txProgress: { loaded: 2, total: 3 },
    });
    vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
    let finishHide!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finishHide = () => resolve({});
        }),
    );
    useStore.getState().hideTx(2);
    vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "created" });
    let finishRead!: () => void;
    const read = vi.spyOn(api, "snapshot").mockReturnValue(
        new Promise((resolve) => {
            finishRead = () =>
                resolve({ ...before, transactions: [{ ...tx(1), transferId: "created" }] });
        }),
    );
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(read).toHaveBeenCalledOnce());
    finishHide();
    await vi.waitFor(() => expect(api.transactions).toHaveBeenCalledOnce());
    finishRead();
    const result = await conversion;
    expect(result.transferId).toBe("created");
    expect(result.refreshError).toBe("Transaction list changed during refresh. Please retry.");
    expect(useStore.getState().snapshot!.transactions[0]!.transferId).toBeNull();
});

it.each([100, -100])(
    "updates saved demo categories through merge and deletion (%i)",
    async (amount) => {
        seed({
            accounts: [{ id: 1 }, { id: 2 }],
            categories: [{ id: 2 }, { id: 3 }, { id: 4 }],
            transactions: [tx(1, { amount, categoryId: 2 }), tx(2, { amount, categoryId: 4 })],
        });
        const first = await useStore.getState().convertToTransfer(1, 2);
        const second = await useStore.getState().convertToTransfer(2, 2);
        await useStore.getState().mergeCategory(2, 3);
        await useStore.getState().splitTransfer(first.transferId);
        expect(useStore.getState().snapshot!.transactions.find((t) => t.id === 1)?.categoryId).toBe(
            3,
        );
        await useStore.getState().deleteCategory(4);
        await useStore.getState().splitTransfer(second.transferId);
        expect(
            useStore.getState().snapshot!.transactions.find((t) => t.id === 2)?.categoryId,
        ).toBeNull();
    },
);

it("does not overwrite a newer successful snapshot with an older load error", async () => {
    setPath("/transactions");
    let fail!: (error: Error) => void;
    const current = buildSnapshot({ transactions: [tx(9)] });
    vi.spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                fail = reject;
            }),
        )
        .mockResolvedValue(current);
    const stale = useStore.getState().load();
    await expect(useStore.getState().load()).resolves.toBeNull();
    fail(new Error("old request"));
    await expect(stale).resolves.toBe("Error: old request");
    expect(useStore.getState().error).toBeNull();
    expect(useStore.getState().snapshot).toEqual(current);
});

it("does not refresh another session after an in-flight hide finishes", async () => {
    setPath("/transactions");
    seed({ transactions: [tx(1)] });
    let finish!: () => void;
    const patch = vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValue(buildSnapshot({ transactions: [tx(9)] }));
    useStore.getState().hideTx(1);
    await vi.waitFor(() => expect(patch).toHaveBeenCalledOnce());
    useStore.getState().logout();
    await useStore.getState().load();
    finish();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot!.transactions[0]!.id).toBe(9);
});

it.each([100, -100])(
    "preserves saved categories on unrelated demo transfers during deletion (%i)",
    async (amount) => {
        seed({
            accounts: [{ id: 1 }, { id: 2 }],
            categories: [{ id: 2 }, { id: 3 }],
            transactions: [tx(1, { amount, categoryId: 2 }), tx(2, { amount, categoryId: 3 })],
        });
        const first = await useStore.getState().convertToTransfer(1, 2);
        const second = await useStore.getState().convertToTransfer(2, 2);
        await useStore.getState().deleteCategory(2);
        await useStore.getState().splitTransfer(first.transferId);
        await useStore.getState().splitTransfer(second.transferId);
        expect(
            useStore.getState().snapshot!.transactions.find((t) => t.id === 1)?.categoryId,
        ).toBeNull();
        expect(useStore.getState().snapshot!.transactions.find((t) => t.id === 2)?.categoryId).toBe(
            3,
        );
    },
);

it("retains incomplete-ledger progress when conversion refresh fails", async () => {
    setPath("/transactions");
    const snapshot = buildSnapshot({ transactions: [tx(1)], transactionsTotal: 10 });
    useStore.setState({ snapshot, loading: false, txProgress: { loaded: 1, total: 10 } });
    vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "committed" });
    vi.spyOn(api, "snapshot").mockRejectedValue(new Error("offline"));
    await useStore.getState().convertToTransfer(1, 2);
    expect(useStore.getState().txProgress).toEqual({ loaded: 1, total: 10 });
    expect(useStore.getState().error).toBeNull();
});

it("does not refresh an obsolete hide over a later queued unhide", async () => {
    setPath("/transactions");
    const original = tx(1);
    seed({ transactions: [original] });
    let finish!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({ transferId: "created" });
        }),
    );
    const linked = { ...original, transferId: "created" };
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(buildSnapshot({ transactions: [linked] }))
        .mockResolvedValue(buildSnapshot({ transactions: [] }));
    const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(1);
    useStore.getState().unhideTx(1);
    finish();
    await conversion;
    await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot!.transactions).toEqual([linked]);
});

it("reconciles a committed hide locally without another fallible snapshot read", async () => {
    setPath("/transactions");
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
        .mockResolvedValueOnce(buildSnapshot({ transactions: [linked], transactionsTotal: 1 }))
        .mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(1);
    finish();
    await conversion;
    await vi.waitFor(() => expect(useStore.getState().snapshot!.transactions).toEqual([]));
    expect(useStore.getState().snapshot!.transactionsTotal).toBe(0);
    expect(useStore.getState().hiddenTx).toEqual([{ ...linked, hidden: true }]);
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().error).toBeNull();
});

it.each([undefined, 20])(
    "reapplies only the confirmed hide and preserves cached rows (total=%s)",
    async (total) => {
        setPath("/transactions");
        const original = tx(4);
        const other = tx(2);
        const hidden = { ...tx(9), hidden: true };
        seed({ transactions: [other, original] });
        let finish!: () => void;
        const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({ transferId: "created" });
            }),
        );
        const linked = { ...original, transferId: "created", categoryId: null };
        const server = buildSnapshot({ transactions: [other, linked] });
        if (total !== undefined) server.transactionsTotal = total;
        vi.spyOn(api, "snapshot").mockResolvedValue(server);
        vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
        vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
        let finishHide!: () => void;
        const patch = vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finishHide = () => resolve({});
            }),
        );
        const conversion = useStore.getState().convertToTransfer(4, 2);
        await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
        useStore.getState().hideTx(4);
        finish();
        await conversion;
        await vi.waitFor(() => expect(patch).toHaveBeenCalledOnce());
        useStore.setState({ hiddenTx: [hidden, { ...original, hidden: true }] });
        finishHide();
        await vi.waitFor(() => expect(useStore.getState().snapshot!.transactions).toEqual([other]));
        expect(useStore.getState().snapshot!.transactionsTotal).toBe((total ?? 2) - 1);
        expect(useStore.getState().hiddenTx).toEqual([{ ...linked, hidden: true }, hidden]);
    },
);

it.each([false, true])(
    "does not remove another row when the refreshed snapshot already excludes the hidden row (omit total=%s)",
    async (omitTotal) => {
        setPath("/transactions");
        seed({ transactions: [tx(1), tx(2)] });
        let finishHide!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finishHide = () => resolve({});
            }),
        );
        const server = buildSnapshot({ transactions: [tx(2)], transactionsTotal: 1 });
        if (omitTotal) delete server.transactionsTotal;
        const read = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(server)
            .mockRejectedValue(new Error("unnecessary reload"));
        vi.spyOn(api, "hiddenTx").mockResolvedValue({
            rows: [{ ...tx(1), hidden: true }],
            total: 1,
        });
        useStore.getState().hideTx(1);
        await useStore.getState().load();
        finishHide();
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(useStore.getState().snapshot).toEqual(server);
        expect(useStore.getState().hiddenTx).toEqual([{ ...tx(1), hidden: true }]);
        expect(read).toHaveBeenCalledOnce();
        expect(useStore.getState().toast).toBeNull();
    },
);

it("does not apply an old hide after the token changes outside the store", async () => {
    setPath("/transactions");
    localStorage.setItem("monori_token", "previous-session");
    seed({ transactions: [tx(1)] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    useStore.getState().hideTx(1);
    const current = buildSnapshot({
        transactions: [tx(9, { description: "Loaded before the token changed" })],
        transactionsTotal: 2,
    });
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(current)
        .mockRejectedValue(new Error("unnecessary new-session read"));
    vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
    await useStore.getState().load();
    const hiddenBefore = useStore.getState().hiddenTx;
    localStorage.setItem("monori_token", "new-session");
    finish();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useStore.getState().snapshot).toEqual(current);
    expect(useStore.getState().hiddenTx).toEqual(hiddenBefore);
    expect(read).toHaveBeenCalledOnce();
    expect(useStore.getState().toast).toBeNull();
});

it("restores a committed hide when a later queued unhide is rejected after conversion", async () => {
    setPath("/transactions");
    const original = tx(2);
    const other = tx(1);
    seed({ transactions: [other, original] });
    let finish!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({ transferId: "created" });
        }),
    );
    const linked = { ...original, transferId: "created", categoryId: null };
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [other, linked], transactionsTotal: 2 }),
    );
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
    vi.spyOn(api, "patchTx")
        .mockResolvedValueOnce({})
        .mockRejectedValueOnce(new Error("unhide rejected"));
    const conversion = useStore.getState().convertToTransfer(2, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(2);
    useStore.getState().unhideTx(2);
    finish();
    await conversion;
    await vi.waitFor(() =>
        expect(useStore.getState().toast?.content).toBe("Error: unhide rejected"),
    );
    expect(useStore.getState().snapshot!.transactions).toEqual([other]);
    expect(useStore.getState().snapshot!.transactionsTotal).toBe(1);
    expect(useStore.getState().hiddenTx).toEqual([{ ...linked, hidden: true }]);
});

it("retains the original hidden row when a queued unhide is absent from a light snapshot", async () => {
    setPath("/transactions");
    const original = tx(1, { comment: "Older operation" });
    const latest = tx(3);
    seed({ transactions: [original, tx(2), latest] });
    let finishHide!: () => void;
    vi.spyOn(api, "patchTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishHide = () => resolve({});
            }),
        )
        .mockRejectedValueOnce(new Error("unhide rejected"));
    useStore.getState().hideTx(1);
    useStore.getState().unhideTx(1);
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [latest], transactionsTotal: 3 }),
    );
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
    vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
    await useStore.getState().load();
    finishHide();
    await vi.waitFor(() =>
        expect(useStore.getState().toast?.content).toBe("Error: unhide rejected"),
    );
    expect(useStore.getState().snapshot!.transactions).toEqual([latest]);
    expect(useStore.getState().snapshot!.transactionsTotal).toBe(2);
    expect(useStore.getState().hiddenTx).toEqual([{ ...original, hidden: true }]);
});

it("corrects demo accounts and restores categories on split", async () => {
    seed({
        accounts: [{ id: 1 }, { id: 2 }],
        transactions: [
            tx(7, { amount: -500, accountId: 1, categoryId: 3 }),
            tx(8, { amount: 500, accountId: 1, categoryId: 4 }),
        ],
    });
    const store = useStore.getState();
    await expect(store.linkTransfer(7, 8)).rejects.toThrow("different accounts");
    const id = await store.linkTransfer(7, 8, {
        originalAccounts: [1, 1],
        accountNames: ["Card", "Cash"],
        toAccountId: 2,
    });
    expect(useStore.getState().snapshot!.transactions.map((t) => t.accountId)).toEqual([1, 2]);
    await store.splitTransfer(id);
    expect(useStore.getState().snapshot!.transactions.map((t) => t.categoryId)).toEqual([3, 4]);
});

it("submits reviewed accounts and reloads the remote ledger", async () => {
    setPath("/transactions");
    const link = vi.spyOn(api, "linkTransfer").mockResolvedValue({ transferId: "linked" });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    const review: TransferReview = {
        originalAccounts: [1, 1],
        accountNames: ["Card", "Cash"],
        toAccountId: 2,
    };
    await expect(useStore.getState().linkTransfer(7, 8, review)).resolves.toBe("linked");
    expect(link).toHaveBeenCalledWith({ outTxId: 7, inTxId: 8, ...review });
    expect(load).toHaveBeenCalledOnce();
});

it("links loaded remote rows without reloading the ledger", async () => {
    setPath("/transactions");
    seed({
        transactions: [
            tx(7, { accountId: 1, amount: -500, categoryId: 3 }),
            tx(8, { accountId: 2, amount: 500, categoryId: 4 }),
        ],
    });
    vi.spyOn(api, "linkTransfer").mockResolvedValue({ transferId: "linked" });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    await useStore.getState().linkTransfer(7, 8);
    expect(load).not.toHaveBeenCalled();
    const snapshot = useStore.getState().snapshot!;
    expect(snapshot.transactions).toMatchObject(
        [7, 8].map((id) => ({ id, transferId: "linked", categoryId: null })),
    );
    expect(snapshot.transfers).toMatchObject([{ id: "linked", outCategoryId: 3, inCategoryId: 4 }]);
});

it("distinguishes a failed refresh from a failed split and stops on the first failure", async () => {
    setPath("/transactions");
    const load = vi.fn().mockResolvedValue("offline");
    useStore.setState({ load });
    const split = vi.spyOn(api, "splitTransfer").mockResolvedValue({ ok: true });
    await expect(useStore.getState().splitTransfer(["a", "a", "b"])).rejects.toThrow(
        "All selected transfers were split. Refresh failed: offline. Reload the page.",
    );
    expect(split.mock.calls).toEqual([["a"], ["b"]]);
    split.mockClear().mockRejectedValueOnce(new Error("conflict"));
    await expect(useStore.getState().splitTransfer(["c", "d"])).rejects.toThrow(
        "0 of 2 transfers split. Error: conflict Refresh failed: offline. Reload the page.",
    );
    expect(split.mock.calls).toEqual([["c"]]);
    expect(load).toHaveBeenCalledTimes(2);
    expect(load).toHaveBeenCalledWith({ preserveView: true });
    load.mockResolvedValue(null);
    await expect(useStore.getState().splitTransfer("e")).resolves.toBeUndefined();
});
