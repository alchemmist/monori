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
    let finishSecond!: () => void;
    vi.spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishFirst = () => resolve(buildSnapshot({ transactions: [tx(2)] }));
            }),
        )
        .mockReturnValue(
            new Promise((resolve) => {
                finishSecond = () => resolve(buildSnapshot({ transactions: [tx(3)] }));
            }),
        );
    const first = useStore.getState().load({ preserveView: true });
    const second = useStore.getState().load({ preserveView: true });
    finishFirst();
    expect(await first).toBe("Transaction list changed during refresh. Please retry.");
    expect(useStore.getState().snapshot!.transactions).toEqual([tx(1)]);
    finishSecond();
    await second;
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
        const otherHidden = { ...tx(9), hidden: true };
        const before = seed({ transactions: [original], transactionsTotal: 1 });
        if (omitTotal) delete before.transactionsTotal;
        useStore.setState({ hiddenTx: [hidden, otherHidden] });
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
            rows: isHidden ? [hidden, otherHidden] : [otherHidden],
            total: isHidden ? 2 : 1,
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
        expect(useStore.getState().snapshot!.transactions).toEqual([
            original,
            { ...hidden, hidden: false },
        ]);
        await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual([otherHidden]));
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
        if (!readFails) expect(useStore.getState().toast).toBeNull();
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

it("retains the newest queued PATCH tail when an earlier write finishes", async () => {
    seed({ transactions: [tx(1)] });
    let firstDone!: () => void;
    let secondDone!: () => void;
    const patch = vi
        .spyOn(api, "patchTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                firstDone = () => resolve({});
            }),
        )
        .mockReturnValueOnce(
            new Promise((resolve) => {
                secondDone = () => resolve({});
            }),
        )
        .mockResolvedValue({});
    const first = useStore.getState().updateTransaction(1, { comment: "first" });
    const second = useStore.getState().updateTransaction(1, { comment: "second" });
    firstDone();
    await first;
    await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    const third = useStore.getState().updateTransaction(1, { comment: "third" });
    expect(patch).toHaveBeenCalledTimes(2);
    secondDone();
    await second;
    await third;
    expect(patch).toHaveBeenCalledTimes(3);
    expect(useStore.getState().snapshot!.transactions[0]!.comment).toBe("third");
});

it("does not undo a category merge when a previously committed edit response arrives", async () => {
    seed({
        categories: [{ id: 1 }, { id: 2 }, { id: 3 }],
        transactions: [tx(1, { categoryId: 1 })],
    });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    vi.spyOn(api, "mergeCategory").mockResolvedValue({});
    const edit = useStore.getState().updateTransaction(1, { categoryId: 2 });
    await useStore.getState().mergeCategory(2, 3);
    finish();
    await edit;
    expect(useStore.getState().snapshot!.transactions[0]!.categoryId).toBe(3);
    expect(useStore.getState().snapshot!.categories.map((row) => row.id)).toEqual([1, 3]);
});

it("does not overwrite a newer optimistic field while reconciling an earlier saved edit", async () => {
    const before = seed({ transactions: [tx(1)] });
    let firstDone!: () => void;
    let secondDone!: () => void;
    const patch = vi
        .spyOn(api, "patchTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                firstDone = () => resolve({});
            }),
        )
        .mockReturnValueOnce(
            new Promise((resolve) => {
                secondDone = () => resolve({});
            }),
        );
    vi.spyOn(api, "snapshot").mockResolvedValue(before);
    const first = useStore.getState().updateTransaction(1, { comment: "first" });
    await useStore.getState().load();
    const second = useStore.getState().updateTransaction(1, { comment: "latest" });
    firstDone();
    await first;
    await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    expect(useStore.getState().snapshot!.transactions[0]!.comment).toBe("latest");
    secondDone();
    await second;
    expect(useStore.getState().snapshot!.transactions[0]!.comment).toBe("latest");
});

it("refills an off-page saved edit and discards the older page captured before it", async () => {
    const older = tx(1);
    const latest = tx(2);
    seed({ transactions: [older, latest] });
    let finishPatch!: () => void;
    let finishOldPage!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finishPatch = () => resolve({});
        }),
    );
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [latest], transactionsTotal: 2 }),
    );
    const pages = vi
        .spyOn(api, "transactions")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishOldPage = () => resolve({ rows: [older], total: 2 });
            }),
        )
        .mockResolvedValue({ rows: [{ ...older, comment: "saved" }], total: 2 });
    const edit = useStore.getState().updateTransaction(1, { comment: "saved" });
    await useStore.getState().load();
    finishPatch();
    await edit;
    finishOldPage();
    await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
    expect(useStore.getState().snapshot!.transactions).toEqual([
        { ...older, comment: "saved" },
        latest,
    ]);
    expect(pages).toHaveBeenCalledTimes(2);
});

it("does not invalidate another snapshot request when a saved edit has no active fill", async () => {
    const before = seed({ transactions: [tx(1)] });
    const after = buildSnapshot({ transactions: [tx(1, { comment: "saved" }), tx(9)] });
    let finishPatch!: () => void;
    let finishRead!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finishPatch = () => resolve({});
        }),
    );
    vi.spyOn(api, "snapshot")
        .mockResolvedValueOnce(before)
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishRead = () => resolve(after);
            }),
        );
    const edit = useStore.getState().updateTransaction(1, { comment: "saved" });
    await useStore.getState().load();
    const refresh = useStore.getState().load();
    finishPatch();
    await edit;
    finishRead();
    await expect(refresh).resolves.toBeNull();
    expect(useStore.getState().snapshot).toEqual(after);
});

it.each([false, true])(
    "discards a snapshot invalidated by inserting a transaction during the fill (preserve=%s)",
    async (preserve) => {
        const before = buildSnapshot({ transactions: [tx(1)], transactionsTotal: 2 });
        let finishRead!: () => void;
        vi.spyOn(api, "snapshot")
            .mockResolvedValueOnce(before)
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishRead = () => resolve(before);
                }),
            );
        vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
        vi.spyOn(api, "createTx").mockResolvedValue({ id: 3 });
        await useStore.getState().load();
        const refresh = useStore.getState().load({ preserveView: preserve });
        await useStore.getState().addTransaction({ date: "2026-03-06", amount: -50, accountId: 1 });
        finishRead();
        await expect(refresh).resolves.toBe(
            "Transaction list changed during refresh. Please retry.",
        );
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(3);
    },
);

it("ignores an older normal-load error while a newer preserving read is still pending", async () => {
    const before = seed({ transactions: [tx(1)] });
    let failFirst!: () => void;
    let finishSecond!: () => void;
    vi.spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                failFirst = () => reject(new Error("obsolete"));
            }),
        )
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishSecond = () => resolve(before);
            }),
        );
    const first = useStore.getState().load();
    const second = useStore.getState().load({ preserveView: true });
    failFirst();
    await first;
    expect(useStore.getState().error).toBeNull();
    finishSecond();
    await expect(second).resolves.toBeNull();
});

it("does not clear a restarted fill when an obsolete normal snapshot read fails", async () => {
    const before = buildSnapshot({ transactions: [tx(1)], transactionsTotal: 2 });
    let failRead!: () => void;
    vi.spyOn(api, "snapshot")
        .mockResolvedValueOnce(before)
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                failRead = () => reject(new Error("obsolete"));
            }),
        );
    vi.spyOn(api, "transactions").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "createTx").mockResolvedValue({ id: 3 });
    await useStore.getState().load();
    const refresh = useStore.getState().load();
    await useStore.getState().addTransaction({ date: "2026-03-06", amount: -50, accountId: 1 });
    failRead();
    await refresh;
    expect(useStore.getState().error).toBeNull();
    expect(useStore.getState().txProgress).toEqual({ loaded: 2, total: 3 });
    expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
});

it.each([
    [true, "logout"],
    [false, "logout"],
    [true, "newer"],
    [false, "newer"],
] as const)(
    "drops an obsolete visibility-refresh failure (hide=%s, superseded by=%s)",
    async (hide, supersededBy) => {
        const original = tx(1, { hidden: false });
        const middle = tx(5);
        const latest = tx(10);
        const otherHidden = { ...tx(9), hidden: true };
        let serverHidden = !hide;
        seed({ transactions: hide ? [original, middle, latest] : [middle, latest] });
        useStore.setState({
            hiddenTx: hide ? [otherHidden] : [{ ...original, hidden: true }, otherHidden],
        });
        let finishFirst!: () => void;
        let finishSecond!: () => void;
        const patch = vi
            .spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishFirst = () => {
                        serverHidden = hide;
                        resolve({});
                    };
                }),
            )
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishSecond = () => {
                        serverHidden = !hide;
                        resolve({});
                    };
                }),
            );
        vi.spyOn(api, "hiddenTx").mockImplementation(async () => ({
            rows: serverHidden ? [{ ...original, hidden: true }, otherHidden] : [otherHidden],
            total: serverHidden ? 2 : 1,
        }));
        let finishPage!: () => void;
        vi.spyOn(api, "transactions").mockReturnValue(
            new Promise((resolve) => {
                finishPage = () => resolve({ rows: [middle, original], total: 3 });
            }),
        );
        let failRead!: () => void;
        const read = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(
                buildSnapshot({ transactions: [latest], transactionsTotal: hide ? 3 : 2 }),
            )
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    failRead = () => reject(new Error("obsolete read"));
                }),
            )
            .mockImplementation(async () =>
                buildSnapshot({
                    transactions: serverHidden ? [middle, latest] : [original, middle, latest],
                    transactionsTotal: serverHidden ? 2 : 3,
                }),
            );
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        await useStore.getState().load();
        finishFirst();
        await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
        if (supersededBy === "logout") {
            useStore.getState().logout();
            failRead();
            await new Promise((resolve) => setTimeout(resolve, 0));
            expect(useStore.getState().toast).toBeNull();
            expect(useStore.getState().hiddenTx).toBeNull();
            return;
        }
        if (hide) {
            await useStore.getState().loadHiddenTx();
            useStore.getState().unhideTx(1);
        } else {
            finishPage();
            await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
            useStore.getState().hideTx(1);
        }
        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        failRead();
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(useStore.getState().toast).toBeNull();
        finishSecond();
        await vi.waitFor(() =>
            expect(useStore.getState().snapshot!.transactions).toEqual(
                hide ? [original, middle, latest] : [middle, latest],
            ),
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(hide ? 3 : 2);
        await vi.waitFor(() =>
            expect(useStore.getState().hiddenTx).toEqual(
                hide ? [otherHidden] : [{ ...original, hidden: true }, otherHidden],
            ),
        );
        expect(useStore.getState().toast).toBeNull();
    },
);

it.each([false, true])(
    "starts a new confirmed-visibility baseline after a completed operation (initially hidden=%s)",
    async (initiallyHidden) => {
        const original = tx(1, { hidden: false });
        const hidden = { ...original, hidden: true };
        const other = tx(2);
        seed({ transactions: initiallyHidden ? [other] : [original, other] });
        useStore.setState({ hiddenTx: initiallyHidden ? [hidden] : [] });
        const patch = vi
            .spyOn(api, "patchTx")
            .mockResolvedValueOnce({})
            .mockRejectedValueOnce(new Error("later rejected"));
        if (initiallyHidden) useStore.getState().unhideTx(1);
        else useStore.getState().hideTx(1);
        await new Promise((resolve) => setTimeout(resolve, 0));
        vi.spyOn(api, "snapshot").mockResolvedValue(
            buildSnapshot({
                transactions: initiallyHidden ? [other] : [original, other],
                transactionsTotal: initiallyHidden ? 1 : 2,
            }),
        );
        vi.spyOn(api, "hiddenTx").mockResolvedValue({
            rows: initiallyHidden ? [hidden] : [],
            total: initiallyHidden ? 1 : 0,
        });
        await useStore.getState().load();
        await vi.waitFor(() =>
            expect(useStore.getState().hiddenTx).toEqual(initiallyHidden ? [hidden] : []),
        );
        if (initiallyHidden) useStore.getState().unhideTx(1);
        else useStore.getState().hideTx(1);
        await vi.waitFor(() =>
            expect(useStore.getState().toast?.content).toBe("Error: later rejected"),
        );
        expect(patch).toHaveBeenCalledTimes(2);
        expect(useStore.getState().snapshot!.transactions).toEqual(
            initiallyHidden ? [other] : [original, other],
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(initiallyHidden ? 1 : 2);
        expect(useStore.getState().hiddenTx).toEqual(initiallyHidden ? [hidden] : []);
    },
);

it.each([false, true])(
    "does not let an old session clear a newer visibility queue with the same token (old hide=%s)",
    async (oldHide) => {
        localStorage.setItem("monori_token", "session");
        const old = tx(1, { description: "Old session", hidden: false });
        seed({ transactions: oldHide ? [old] : [] });
        useStore.setState({ hiddenTx: oldHide ? [] : [{ ...old, hidden: true }] });
        let finishOld!: () => void;
        let failNew!: () => void;
        const patch = vi
            .spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishOld = () => resolve({});
                }),
            )
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    failNew = () => reject(new Error("second rejected"));
                }),
            )
            .mockRejectedValueOnce(new Error("latest rejected"));
        if (oldHide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        useStore.getState().logout();
        localStorage.setItem("monori_token", "session");
        const current = tx(1, { description: "New session", hidden: false });
        const hidden = { ...current, hidden: true };
        seed({ transactions: oldHide ? [] : [current] });
        useStore.setState({ hiddenTx: oldHide ? [hidden] : [] });
        if (oldHide) useStore.getState().unhideTx(1);
        else useStore.getState().hideTx(1);
        finishOld();
        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        expect(useStore.getState().snapshot!.transactions).toEqual(oldHide ? [current] : []);
        expect(useStore.getState().hiddenTx).toEqual(oldHide ? [] : [hidden]);
        if (oldHide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        expect(patch).toHaveBeenCalledTimes(2);
        failNew();
        await vi.waitFor(() =>
            expect(useStore.getState().toast?.content).toBe("Error: latest rejected"),
        );
        expect(useStore.getState().snapshot!.transactions).toEqual(oldHide ? [] : [current]);
        expect(useStore.getState().hiddenTx).toEqual(oldHide ? [hidden] : []);
    },
);

it("does not duplicate a hidden row returned by a read before unhide fails", async () => {
    const original = { ...tx(1), hidden: true };
    const other = { ...tx(9), hidden: true };
    seed({ transactions: [] });
    useStore.setState({ hiddenTx: [original, other] });
    let fail!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((_, reject) => {
            fail = () => reject(new Error("unhide rejected"));
        }),
    );
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [original, other], total: 2 });
    useStore.getState().unhideTx(1);
    await useStore.getState().loadHiddenTx();
    fail();
    await vi.waitFor(() =>
        expect(useStore.getState().toast?.content).toBe("Error: unhide rejected"),
    );
    expect(useStore.getState().snapshot!.transactions).toEqual([]);
    expect(useStore.getState().snapshot!.transactionsTotal).toBe(0);
    expect(useStore.getState().hiddenTx).toEqual([original, other]);
});

it("retains a saved manual row when a preserving read started on a complete ledger", async () => {
    const before = seed({ transactions: [tx(1)], transactionsTotal: 1 });
    let finishRead!: () => void;
    const read = vi.spyOn(api, "snapshot").mockReturnValueOnce(
        new Promise((resolve) => {
            finishRead = () => resolve(before);
        }),
    );
    vi.spyOn(api, "createTx").mockResolvedValue({ id: 2 });
    const refresh = useStore.getState().load({ preserveView: true });
    const manual = await useStore
        .getState()
        .addTransaction({ date: "2026-03-06", amount: 50, accountId: 1 });
    finishRead();
    await expect(refresh).resolves.toBe("Transaction list changed during refresh. Please retry.");
    expect(useStore.getState().snapshot!.transactions).toEqual([tx(1), manual]);
    expect(useStore.getState().snapshot!.transactionsTotal).toBe(2);
    read.mockResolvedValue(buildSnapshot({ transactions: [tx(1), manual], transactionsTotal: 2 }));
    await expect(useStore.getState().load({ preserveView: true })).resolves.toBeNull();
});

it.each(["merged", "deleted", "clear", "existing"])(
    "reconciles category edits against the current category list (%s)",
    async (mode) => {
        const original = tx(1, { categoryId: 1, refundIds: [2] });
        const refund = tx(2, { categoryId: 1, refundOfId: 1 });
        seed({ categories: [{ id: 1 }, { id: 2 }, { id: 3 }], transactions: [original, refund] });
        let finish!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve) => {
                finish = () => resolve({});
            }),
        );
        const savedCategory = mode === "clear" ? null : mode === "existing" ? 3 : 2;
        const currentCategory = mode === "merged" ? 3 : mode === "deleted" ? null : 1;
        const after = buildSnapshot({
            categories: [{ id: 1 }, { id: 3 }],
            transactions: [
                { ...original, categoryId: currentCategory },
                { ...refund, categoryId: currentCategory },
            ],
        });
        vi.spyOn(api, "snapshot").mockResolvedValue(after);
        const edit = useStore.getState().updateTransaction(1, { categoryId: savedCategory });
        await useStore.getState().load();
        finish();
        await edit;
        const expected = mode === "merged" || mode === "deleted" ? currentCategory : savedCategory;
        expect(useStore.getState().snapshot!.transactions.map((row) => row.categoryId)).toEqual([
            expected,
            expected,
        ]);
    },
);

it.each([false, true])(
    "reports only a current hidden-list read failure (superseded=%s)",
    async (superseded) => {
        const hidden = { ...tx(9), hidden: true };
        seed();
        useStore.setState({ hiddenTx: [hidden] });
        let fail!: () => void;
        vi.spyOn(api, "hiddenTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    fail = () => reject(new Error("hidden read failed"));
                }),
            )
            .mockResolvedValue({ rows: [hidden], total: 1 });
        const first = useStore.getState().loadHiddenTx();
        if (superseded) await useStore.getState().loadHiddenTx();
        fail();
        await first;
        expect(useStore.getState().hiddenTx).toEqual([hidden]);
        if (superseded) expect(useStore.getState().toast).toBeNull();
        else
            expect(useStore.getState().toast).toEqual({
                title: "Failed to load hidden transactions",
                theme: "danger",
                content: "Error: hidden read failed",
            });
    },
);

it.each([
    [true, true],
    [true, false],
    [false, true],
    [false, false],
])(
    "preserves pending visibility through a hidden-list retry before PATCH settles (hide=%s, succeeds=%s)",
    async (hide, succeeds) => {
        const original = tx(1, { hidden: false });
        const hidden = { ...original, hidden: true };
        const otherVisible = tx(2);
        const otherHidden = { ...tx(9), hidden: true };
        seed({ transactions: hide ? [original, otherVisible] : [otherVisible] });
        useStore.setState({ hiddenTx: hide ? [otherHidden] : [hidden, otherHidden] });
        const oldHidden = hide ? [otherHidden] : [hidden, otherHidden];
        let settlePatch!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((resolve, reject) => {
                settlePatch = () => (succeeds ? resolve({}) : reject(new Error("rejected")));
            }),
        );
        let finishRead!: () => void;
        const read = vi
            .spyOn(api, "hiddenTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishRead = () => resolve({ rows: oldHidden, total: oldHidden.length });
                }),
            )
            .mockResolvedValue({ rows: oldHidden, total: oldHidden.length });
        const loading = useStore.getState().loadHiddenTx();
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        finishRead();
        await loading;
        expect(read).toHaveBeenCalledTimes(2);
        expect(useStore.getState().hiddenTx).toEqual(hide ? [hidden, otherHidden] : [otherHidden]);
        expect(useStore.getState().snapshot!.transactions).toEqual(
            hide ? [otherVisible] : [original, otherVisible],
        );
        settlePatch();
        await new Promise((resolve) => setTimeout(resolve, 0));
        const finallyHidden = succeeds ? hide : !hide;
        expect(useStore.getState().hiddenTx).toEqual(
            finallyHidden ? [hidden, otherHidden] : [otherHidden],
        );
        expect(useStore.getState().snapshot!.transactions).toEqual(
            finallyHidden ? [otherVisible] : [original, otherVisible],
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(finallyHidden ? 1 : 2);
    },
);

it("retains fresh server metadata when a confirmed hidden row is read before PATCH acknowledgement", async () => {
    const original = tx(1);
    const other = { ...tx(9), hidden: true };
    seed({ transactions: [original] });
    useStore.setState({ hiddenTx: [other] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    useStore.getState().hideTx(1);
    const confirmed = { ...original, transferId: "created", categoryId: null, hidden: true };
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [other, confirmed], total: 2 });
    await useStore.getState().loadHiddenTx();
    expect(useStore.getState().hiddenTx).toEqual([confirmed, other]);
    finish();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useStore.getState().hiddenTx).toEqual([confirmed, other]);
});

it.each([false, true])(
    "does not carry completed demo visibility into a real hidden-list read (hide=%s)",
    async (hide) => {
        setPath("/demo");
        const demo = tx(1, { description: "Demo", hidden: false });
        seed({ transactions: hide ? [demo] : [] });
        useStore.setState({ hiddenTx: hide ? [] : [{ ...demo, hidden: true }] });
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        setPath("/transactions");
        const real = { ...tx(1, { description: "Real" }), hidden: true };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [] }), hiddenTx: null });
        vi.spyOn(api, "hiddenTx").mockResolvedValue({
            rows: hide ? [] : [real],
            total: hide ? 0 : 1,
        });
        await useStore.getState().loadHiddenTx();
        expect(useStore.getState().hiddenTx).toEqual(hide ? [] : [real]);
    },
);

it("uses refreshed transfer metadata while the hide has not committed yet", async () => {
    const original = tx(1, { date: "2026-03-06" });
    const otherVisible = tx(2);
    const otherHidden = { ...tx(9), hidden: true };
    seed({ transactions: [otherVisible, original] });
    useStore.setState({ hiddenTx: [otherHidden] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    useStore.getState().hideTx(1);
    const linked = { ...original, transferId: "created", categoryId: null };
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [otherVisible, linked], transactionsTotal: 2 }),
    );
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [otherHidden], total: 1 });
    await useStore.getState().load();
    await vi.waitFor(() =>
        expect(useStore.getState().hiddenTx).toEqual([otherHidden, { ...linked, hidden: true }]),
    );
    finish();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useStore.getState().snapshot!.transactions).toEqual([otherVisible]);
    expect(useStore.getState().hiddenTx).toEqual([otherHidden, { ...linked, hidden: true }]);
});

it("keeps the active fill when saving an already-visible row without snapshot replacement", async () => {
    const older = tx(1);
    const latest = tx(2);
    let finishPage!: () => void;
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [latest], transactionsTotal: 2 }),
    );
    const pages = vi
        .spyOn(api, "transactions")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishPage = () => resolve({ rows: [older], total: 2 });
            }),
        )
        .mockRejectedValue(new Error("unnecessary restart"));
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    await useStore.getState().load();
    await useStore.getState().updateTransaction(2, { comment: "saved" });
    expect(pages).toHaveBeenCalledOnce();
    finishPage();
    await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
    expect(useStore.getState().snapshot!.transactions).toEqual([
        older,
        { ...latest, comment: "saved" },
    ]);
    expect(useStore.getState().toast).toBeNull();
});

it("does not duplicate a cached hidden row when a preserving snapshot makes it visible", async () => {
    const original = tx(1, { hidden: false });
    const hidden = { ...original, hidden: true };
    const otherVisible = tx(2);
    const otherHidden = { ...tx(9), hidden: true };
    seed({ transactions: [otherVisible] });
    useStore.setState({ hiddenTx: [hidden, otherHidden] });
    vi.spyOn(api, "snapshot").mockResolvedValue(
        buildSnapshot({ transactions: [original, otherVisible], transactionsTotal: 2 }),
    );
    let finishHiddenRead!: () => void;
    const hiddenRead = vi
        .spyOn(api, "hiddenTx")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                finishHiddenRead = () => resolve({ rows: [otherHidden], total: 1 });
            }),
        )
        .mockResolvedValue({ rows: [hidden, otherHidden], total: 2 });
    await useStore.getState().load({ preserveView: true });
    let finishPatch!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finishPatch = () => resolve({});
        }),
    );
    useStore.getState().hideTx(1);
    expect(useStore.getState().hiddenTx).toEqual([hidden, otherHidden]);
    finishPatch();
    await new Promise((resolve) => setTimeout(resolve, 0));
    finishHiddenRead();
    await vi.waitFor(() => expect(hiddenRead).toHaveBeenCalledTimes(2));
    expect(useStore.getState().snapshot!.transactions).toEqual([otherVisible]);
    expect(useStore.getState().hiddenTx).toEqual([hidden, otherHidden]);
});

it("does not overlay an old user's pending hide onto a new token's hidden-list response", async () => {
    localStorage.setItem("monori_token", "old-session");
    seed({ transactions: [tx(1, { description: "Old session" })] });
    let finish!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValue(
        new Promise((resolve) => {
            finish = () => resolve({});
        }),
    );
    useStore.getState().hideTx(1);
    localStorage.setItem("monori_token", "new-session");
    const current = buildSnapshot({ transactions: [tx(1, { description: "New session" })] });
    vi.spyOn(api, "snapshot").mockResolvedValue(current);
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
    await useStore.getState().load();
    await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual([]));
    finish();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(useStore.getState().snapshot).toEqual(current);
    expect(useStore.getState().hiddenTx).toEqual([]);
});

it.each([
    [true, true, true],
    [true, true, false],
    [false, true, true],
    [false, true, false],
    [true, false, true],
    [true, false, false],
    [false, false, true],
    [false, false, false],
])(
    "reconciles rejected visibility after a replacement without changing its rows/count (hide=%s, preserve=%s, hidden read first=%s)",
    async (hide, preserve, hiddenReadFirst) => {
        const original = tx(1, { hidden: false });
        const otherVisible = tx(2);
        const otherHidden = { ...tx(9), hidden: true };
        const serverHidden = { ...original, comment: "Server metadata", hidden: true };
        seed({ transactions: hide ? [original, otherVisible] : [otherVisible] });
        useStore.setState({
            hiddenTx: hide ? [otherHidden] : [{ ...original, hidden: true }, otherHidden],
        });
        let rejectPatch!: () => void;
        const patch = vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectPatch = () => reject(new Error("write rejected"));
            }),
        );
        const current = buildSnapshot({
            transactions: hide ? [original, otherVisible] : [otherVisible],
            transactionsTotal: hide ? 2 : 1,
        });
        const read = vi.spyOn(api, "snapshot").mockResolvedValue(current);
        const hiddenRows = hide ? [otherHidden] : [serverHidden, otherHidden];
        const recoveredRows = [...hiddenRows, { ...tx(11), hidden: true }];
        let finishHidden!: () => void;
        let finishRecovery!: () => void;
        const hiddenRead = vi
            .spyOn(api, "hiddenTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishHidden = () => resolve({ rows: hiddenRows, total: hiddenRows.length });
                }),
            )
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishRecovery = () =>
                        resolve({ rows: recoveredRows, total: recoveredRows.length });
                }),
            );
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        await useStore.getState().load({ preserveView: preserve });
        if (hiddenReadFirst) {
            finishHidden();
            await vi.waitFor(() =>
                expect(useStore.getState().hiddenTx?.map((row) => row.id)).toEqual(
                    hide ? [1, 9] : [9],
                ),
            );
        }
        rejectPatch();
        await vi.waitFor(() =>
            expect(useStore.getState().toast?.content).toBe("Error: write rejected"),
        );
        await vi.waitFor(() => expect(hiddenRead).toHaveBeenCalledTimes(2));
        if (!preserve && !hiddenReadFirst) expect(useStore.getState().hiddenTx).toBeNull();
        else {
            expect(useStore.getState().hiddenTx?.map((row) => row.id)).toEqual(hide ? [9] : [1, 9]);
            expect(useStore.getState().hiddenTx?.every((row) => row.hidden === true)).toBe(true);
        }
        expect(useStore.getState().snapshot).toBe(current);
        if (!hiddenReadFirst) finishHidden();
        finishRecovery();
        await vi.waitFor(() => expect(useStore.getState().hiddenTx).toEqual(recoveredRows));
        expect(useStore.getState().snapshot).toBe(current);
        expect(read).toHaveBeenCalledOnce();
        expect(hiddenRead).toHaveBeenCalledTimes(2);
        expect(patch).toHaveBeenCalledOnce();
    },
);

it.each([true, false])(
    "keeps known visible rows out of hidden recovery while its read is pending (hide=%s)",
    async (hide) => {
        const original = tx(1, { hidden: false });
        const latest = tx(2);
        const otherHidden = { ...tx(9), hidden: true };
        seed({ transactions: hide ? [original, latest] : [latest] });
        useStore.setState({
            hiddenTx: hide ? [otherHidden] : [{ ...original, hidden: true }, otherHidden],
        });
        let rejectPatch!: () => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectPatch = () => reject(new Error("write rejected"));
            }),
        );
        const current = buildSnapshot({
            transactions: hide ? [latest] : [original, latest],
            transactionsTotal: 2,
        });
        vi.spyOn(api, "snapshot").mockResolvedValue(current);
        let finishPage!: () => void;
        vi.spyOn(api, "transactions").mockReturnValue(
            new Promise((resolve) => {
                finishPage = () => resolve({ rows: [original], total: 2 });
            }),
        );
        let finishRecovery!: () => void;
        const readHidden = vi
            .spyOn(api, "hiddenTx")
            .mockResolvedValueOnce({ rows: [otherHidden], total: 1 })
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishRecovery = () => resolve({ rows: [otherHidden], total: 1 });
                }),
            );
        if (hide) useStore.getState().hideTx(1);
        else useStore.getState().unhideTx(1);
        await useStore.getState().load({ preserveView: true });
        rejectPatch();
        await vi.waitFor(() => expect(readHidden).toHaveBeenCalledTimes(2));
        expect(useStore.getState().snapshot).toBe(current);
        expect(useStore.getState().hiddenTx).toEqual([otherHidden]);
        finishRecovery();
        if (hide) finishPage();
        await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
        expect(useStore.getState().snapshot!.transactions).toEqual([original, latest]);
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(2);
        expect(useStore.getState().hiddenTx).toEqual([otherHidden]);
    },
);

it.each(["hidden", "visible", "off-page"])(
    "keeps refreshed visibility after two rejected writes while recovery is pending (%s)",
    async (mode) => {
        const original = tx(1, { hidden: false });
        const other = tx(2);
        const otherHidden = { ...tx(9), hidden: true };
        const initiallyHidden = mode !== "off-page";
        const actuallyHidden = mode === "hidden";
        seed({ transactions: initiallyHidden ? [other] : [original, other] });
        useStore.setState({
            hiddenTx: initiallyHidden
                ? [{ ...original, hidden: true }, otherHidden]
                : [otherHidden],
        });
        let failFirst!: () => void;
        let failSecond!: () => void;
        const patch = vi
            .spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    failFirst = () => reject(new Error("first response failed"));
                }),
            )
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    failSecond = () => reject(new Error("second response failed"));
                }),
            );
        if (initiallyHidden) {
            useStore.getState().unhideTx(1);
            useStore.getState().hideTx(1);
        } else {
            useStore.getState().hideTx(1);
            useStore.getState().unhideTx(1);
        }
        failFirst();
        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        const current = buildSnapshot({
            transactions: mode === "visible" ? [original, other] : [other],
            transactionsTotal: actuallyHidden ? 1 : 2,
        });
        vi.spyOn(api, "snapshot").mockResolvedValue(current);
        let finishPage!: () => void;
        vi.spyOn(api, "transactions").mockReturnValue(
            new Promise((resolve) => {
                finishPage = () => resolve({ rows: [original], total: 2 });
            }),
        );
        const hiddenRows = actuallyHidden
            ? [{ ...original, hidden: true }, otherHidden]
            : [otherHidden];
        let finishRecovery!: () => void;
        const hiddenRead = vi
            .spyOn(api, "hiddenTx")
            .mockResolvedValueOnce({ rows: hiddenRows, total: hiddenRows.length })
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    finishRecovery = () => resolve({ rows: hiddenRows, total: hiddenRows.length });
                }),
            );
        await useStore.getState().load({ preserveView: true });
        failSecond();
        await vi.waitFor(() => expect(hiddenRead).toHaveBeenCalledTimes(2));
        expect(useStore.getState().snapshot).toBe(current);
        expect(useStore.getState().hiddenTx).toEqual(hiddenRows);
        finishRecovery();
        if (mode === "off-page") finishPage();
        await vi.waitFor(() => expect(useStore.getState().txProgress).toBeNull());
        expect(useStore.getState().snapshot!.transactions).toEqual(
            actuallyHidden ? [other] : [original, other],
        );
        expect(useStore.getState().snapshot!.transactionsTotal).toBe(actuallyHidden ? 1 : 2);
        expect(useStore.getState().hiddenTx).toEqual(hiddenRows);
    },
);
