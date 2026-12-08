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

it.each([
    [false, false],
    [false, true],
    [true, false],
])(
    "keeps a successful unhide visible across conversion refresh (patch first=%s, omit total=%s)",
    async (patchFirst, omitTotal) => {
        const original = tx(1);
        const hidden = { ...tx(2), hidden: true };
        const before = seed({ transactions: [original], transactionsTotal: 1 });
        if (omitTotal) delete before.transactionsTotal;
        useStore.setState({ hiddenTx: [hidden] });
        let isHidden = true;
        let finishPatch!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finishPatch = () => {
                    isHidden = false;
                    resolve({});
                };
            }),
        );
        useStore.getState().unhideTx(2);
        let finishRead!: () => void;
        const read = vi.spyOn(api, "snapshot").mockReturnValue(
            new Promise((resolve) => {
                finishRead = () => resolve(before);
            }),
        );
        vi.spyOn(api, "hiddenTx").mockImplementation(async () => ({
            rows: isHidden ? [hidden] : [],
            total: isHidden ? 1 : 0,
        }));
        vi.spyOn(api, "convertToTransfer").mockResolvedValue({ transferId: "created" });
        const conversion = useStore.getState().convertToTransfer(1, 3);
        await vi.waitFor(() => expect(read).toHaveBeenCalledOnce());
        if (patchFirst) {
            finishPatch();
            await new Promise((resolve) => setTimeout(resolve, 0));
            finishRead();
        } else {
            finishRead();
            await conversion;
            finishPatch();
        }
        await conversion;
        await vi.waitFor(() =>
            expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2]),
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(2);
        await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual([]));
    },
);

it("refreshes the count and hidden metadata after hiding a row outside the light page", async () => {
    const original = tx(1);
    const latest = tx(10);
    seed({ transactions: [original, latest], transactionsTotal: 2 });
    useStore.setState({ hiddenTx: [] });
    let finishConvert!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finishConvert = () => resolve({ transferId: "created" });
        }),
    );
    const linked = { ...original, transferId: "created", categoryId: null, hidden: true };
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(buildSnapshot({ transactions: [latest], transactionsTotal: 2 }))
        .mockResolvedValue(buildSnapshot({ transactions: [latest], transactionsTotal: 1 }));
    vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "hiddenTx")
        .mockResolvedValueOnce({ rows: [], total: 0 })
        .mockResolvedValue({ rows: [linked], total: 1 });
    let finishHide!: () => void;
    const patch = vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finishHide = () => resolve({});
        }),
    );
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(1);
    finishConvert();
    await conversion;
    await vi.waitFor(() => expect(patch).toHaveBeenCalledOnce());
    finishHide();
    await vi.waitFor(() => expect(useStore.getState().snapshot!.transactionsTotal).toBe(1));
    await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual([linked]));
    expect(useStore.getState().snapshot!.transactions).toEqual([latest]);
    expect(read).toHaveBeenCalledTimes(2);
});

it("keeps every hidden row when a pending hidden read overlaps a committed hide", async () => {
    const original = tx(1);
    const otherHidden = { ...tx(9), hidden: true };
    const newerHidden = { ...tx(10), hidden: true };
    seed({ transactions: [original] });
    useStore.setState({ hiddenTx: [otherHidden] });
    let finishConvert!: () => void;
    const convert = vi.spyOn(api, "convertToTransfer").mockReturnValue(
        new Promise((resolve) => {
            finishConvert = () => resolve({ transferId: "created" });
        }),
    );
    const linked = { ...original, transferId: "created", categoryId: null };
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [linked], transactionsTotal: 1 }),
    );
    let finishHiddenRead!: () => void;
    const readHidden = vi
        .spyOn(api, "hiddenTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishHiddenRead = () => resolve({ rows: [otherHidden, newerHidden], total: 2 });
            }),
        )
        .mockResolvedValue({
            rows: [{ ...linked, hidden: true }, otherHidden, newerHidden],
            total: 3,
        });
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    const conversion = useStore.getState().convertToTransfer(1, 2);
    await vi.waitFor(() => expect(convert).toHaveBeenCalledOnce());
    useStore.getState().hideTx(1);
    finishConvert();
    await conversion;
    await vi.waitFor(() => expect(useStore.getState().snapshot!.transactions).toEqual([]));
    finishHiddenRead();
    await vi.waitFor(() =>
        expect(useStore.getState().hiddenTx).toEqual([
            { ...linked, hidden: true },
            otherHidden,
            newerHidden,
        ]),
    );
    expect(readHidden).toHaveBeenCalledTimes(2);
});

it.each([false, true])(
    "restores confirmed visibility if both queued changes fail (initially hidden=%s)",
    async (initiallyHidden) => {
        const original = tx(1, { hidden: false });
        seed({ transactions: initiallyHidden ? [] : [original] });
        useStore.setState({ hiddenTx: initiallyHidden ? [{ ...original, hidden: true }] : [] });
        const patch = vi.spyOn(api, "patchTx").mockRejectedValue(new Error("rejected"));
        if (initiallyHidden) {
            useStore.getState().unhideTx(1);
            useStore.getState().hideTx(1);
        } else {
            useStore.getState().hideTx(1);
            useStore.getState().unhideTx(1);
        }
        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        await vi.waitFor(() => expect(useStore.getState().toast?.content).toBe("Error: rejected"));
        expect(useStore.getState().snapshot!.transactions).toEqual(
            initiallyHidden ? [] : [original],
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(initiallyHidden ? 0 : 1);
        expect(useStore.getState().hiddenTx).toEqual(
            initiallyHidden ? [{ ...original, hidden: true }] : [],
        );
    },
);

it.each([
    [true, false],
    [true, true],
    [false, false],
    [false, true],
])(
    "reconciles an off-page visibility change with read-only recovery (hide=%s, read fails=%s)",
    async (hide, readFails) => {
        const original = tx(1, { hidden: !hide });
        const middle = tx(5);
        const latest = tx(10);
        seed({ transactions: hide ? [original, middle, latest] : [middle, latest] });
        useStore.setState({ hiddenTx: hide ? [] : [original] });
        let serverHidden = !hide;
        let finish!: () => void;
        const patch = vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finish = () => {
                    serverHidden = hide;
                    resolve({});
                };
            }),
        );
        vi.spyOn(api, "hiddenTx").mockImplementation(async () => ({
            rows: serverHidden ? [{ ...original, hidden: true }] : [],
            total: serverHidden ? 1 : 0,
        }));
        vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
        const afterRows = hide
            ? [middle, latest]
            : [{ ...original, hidden: false }, middle, latest];
        const read = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(
                buildSnapshot({ transactions: [latest], transactionsTotal: hide ? 3 : 2 }),
            );
        if (readFails) read.mockRejectedValueOnce(new Error("refresh offline"));
        read.mockResolvedValue(
            buildSnapshot({ transactions: afterRows, transactionsTotal: afterRows.length }),
        );
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        await useStore.getState().load();
        finish();
        if (readFails) {
            await vi.waitFor(() =>
                expect(useStore.getState().toast?.title).toBe(
                    hide
                        ? "Transaction hidden, but refresh failed"
                        : "Transaction restored, but refresh failed",
                ),
            );
            expect(useStore.getState().toast?.content).toContain("Reload the page");
            expect(useStore.getState().error).toBeNull();
            await useStore.getState().load({ preserveView: true });
        }
        await vi.waitFor(() =>
            expect(useStore.getState().snapshot!.transactions).toEqual(afterRows),
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(afterRows.length);
        await vi.waitFor(() =>
            expect(useStore.getState().hiddenTx).toEqual(
                hide ? [{ ...original, hidden: true }] : [],
            ),
        );
        expect(patch).toHaveBeenCalledOnce();
        expect(read).toHaveBeenCalledTimes(readFails ? 3 : 2);
    },
);

it.each(["logout", "token"])(
    "does not apply a successful unhide to a new session (%s)",
    async (change) => {
        localStorage.setItem("monori_token", "old-session");
        seed({ transactions: [] });
        useStore.setState({ hiddenTx: [{ ...tx(1), hidden: true }] });
        let finish!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({});
            }),
        );
        useStore.getState().unhideTx(1);
        if (change === "logout") useStore.getState().logout();
        else localStorage.setItem("monori_token", "new-session");
        const current = buildSnapshot({ transactions: [tx(9)] });
        const hidden = [{ ...tx(10), hidden: true }];
        useStore.setState({ snapshot: current, hiddenTx: hidden });
        finish();
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(useStore.getState().snapshot).toEqual(current);
        expect(useStore.getState().hiddenTx).toEqual(hidden);
        expect(useStore.getState().toast).toBeNull();
    },
);

it.each([false, true])(
    "keeps the newest visibility intent until its own write settles (initially hidden=%s)",
    async (initiallyHidden) => {
        const original = tx(1, { hidden: false });
        const hidden = { ...original, hidden: true };
        seed({ transactions: initiallyHidden ? [] : [original] });
        useStore.setState({ hiddenTx: initiallyHidden ? [hidden] : [] });
        let finishFirst!: () => void;
        let failSecond!: () => void;
        const patch = vi
            .spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishFirst = () => resolve({});
                }),
            )
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    failSecond = () => reject(new Error("latest write rejected"));
                }),
            );
        if (initiallyHidden) {
            useStore.getState().unhideTx(1);
            useStore.getState().hideTx(1);
        } else {
            useStore.getState().hideTx(1);
            useStore.getState().unhideTx(1);
        }
        finishFirst();
        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        expect(useStore.getState().snapshot!.transactions).toEqual(
            initiallyHidden ? [] : [original],
        );
        expect(useStore.getState().hiddenTx).toEqual(initiallyHidden ? [hidden] : []);
        failSecond();
        await vi.waitFor(() =>
            expect(useStore.getState().toast?.content).toBe("Error: latest write rejected"),
        );
        expect(useStore.getState().snapshot!.transactions).toEqual(
            initiallyHidden ? [original] : [],
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(initiallyHidden ? 1 : 0);
        expect(useStore.getState().hiddenTx).toEqual(initiallyHidden ? [] : [hidden]);
    },
);
