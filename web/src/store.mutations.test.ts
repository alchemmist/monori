import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useStore } from "./store.js";
import { api } from "./api.js";
import { buildSnapshot } from "./test/render.js";

const snapshot = () =>
    buildSnapshot({
        accounts: [{ id: 1, name: "Card", openingBalance: 100, archived: false }],
        groups: [
            { id: 1, name: "Income", kind: "income", sort: 1 },
            { id: 2, name: "Home", kind: "expense", sort: 2 },
        ],
        categories: [
            { id: 1, groupId: 1, name: "Salary", sort: 1 },
            { id: 2, groupId: 2, name: "Food", keywords: "shop", sort: 2 },
        ],
        budgets: [{ categoryId: 2, year: 2026, month: 1, amount: 20 }],
        transactions: [{ id: 1, date: "2026-01-01", amount: 50, accountId: 1, categoryId: 1 }],
        connections: [],
    });

beforeEach(() => {
    window.history.replaceState({}, "", "/demo");
    useStore.setState({ snapshot: snapshot(), toast: null, tabs: [], loading: false });
});
afterEach(() => {
    window.history.replaceState({}, "", "/");
    vi.restoreAllMocks();
});

describe("store demo mutations", () => {
    it.each([
        { path: "/demo", amount: -100 },
        { path: "/demo", amount: 0 },
        { path: "/transactions", amount: -100 },
        { path: "/transactions", amount: 0 },
    ])(
        "rejects a linked refund amount of $amount on $path before changing totals",
        async ({ path, amount }) => {
            window.history.replaceState({}, "", path);
            useStore.setState({
                snapshot: buildSnapshot({
                    transactions: [
                        { id: 1, amount: -10000, refundIds: [2] },
                        { id: 2, amount: 2400, refundOfId: 1 },
                    ],
                }),
                toast: null,
            });
            const before = useStore.getState().snapshot;
            const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});

            await useStore.getState().updateTransaction(2, { amount });

            expect(useStore.getState().snapshot).toBe(before);
            expect(patch).not.toHaveBeenCalled();
            expect(useStore.getState().toast).toMatchObject({
                title: "Failed to update transaction",
                theme: "danger",
                content: "A linked refund must remain positive",
            });
        },
    );

    it("suggests, links and unlinks partial refunds locally", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    {
                        id: 1,
                        date: "2026-01-01",
                        amount: -10000,
                        description: "Shop",
                        refundIds: [],
                    },
                    {
                        id: 2,
                        date: "2026-01-02",
                        amount: 2400,
                        description: "Shop refund",
                        categoryId: null,
                    },
                    {
                        id: 3,
                        date: "2026-01-03",
                        amount: 7600,
                        description: "Shop refund",
                        refundOfId: 1,
                    },
                    { id: 4, date: "2026-01-01", amount: -2400, description: "Other" },
                ],
            }),
        });
        const store = useStore.getState();
        await expect(store.refundSuggestions(2)).resolves.toEqual(
            expect.arrayContaining([
                expect.objectContaining({ id: 1 }),
                expect.objectContaining({ id: 4 }),
            ]),
        );
        await store.linkRefund(2, 1);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 2),
        ).toMatchObject({
            refundOfId: 1,
        });
        await store.unlinkRefund(2);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 2),
        ).toMatchObject({
            refundOfId: null,
        });
        await expect(store.refundSuggestions(1)).resolves.toEqual([]);
    });

    it("allows manual demo linking without a matching merchant or amount", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    {
                        id: 1,
                        date: "2026-01-01",
                        amount: -1000,
                        description: "OZON",
                        categoryId: 2,
                    },
                    { id: 2, date: "2026-01-02", amount: 400, description: "Card adjustment" },
                    { id: 3, date: "2026-01-03", amount: -1000, description: "Future" },
                    { id: 4, date: "2026-01-01", amount: -300, description: "Too small" },
                    { id: 5, date: "2026-01-01", amount: -1000, transferId: "transfer" },
                ],
            }),
        });
        const store = useStore.getState();
        await expect(store.refundSuggestions(2)).resolves.toEqual([]);
        await expect(store.refundSuggestions(2, true)).resolves.toEqual([
            expect.objectContaining({ id: 1 }),
        ]);
        await store.linkRefund(2, 1);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 2),
        ).toMatchObject({ refundOfId: 1, categoryId: 2, description: "Card adjustment" });
        await expect(store.refundSuggestions(2)).resolves.toEqual([
            expect.objectContaining({ id: 1 }),
        ]);
    });

    it("moves a demo refund between purchases and tolerates a missing row", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    { id: 1, date: "2026-01-01", amount: -100, refundIds: [3] },
                    { id: 2, date: "2026-01-02", amount: -100, categoryId: 2, refundIds: [] },
                    { id: 3, date: "2026-01-03", amount: 50, refundOfId: 1 },
                ],
            }),
        });

        await useStore.getState().linkRefund(3, 2);
        expect(useStore.getState().snapshot!.transactions).toEqual(
            expect.arrayContaining([
                expect.objectContaining({ id: 1, refundIds: [] }),
                expect.objectContaining({ id: 2, refundIds: [3] }),
                expect.objectContaining({ id: 3, refundOfId: 2, categoryId: 2 }),
            ]),
        );

        await useStore.getState().unlinkRefund(999);
    });

    it("rejects invalid demo refund links", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    { id: 1, date: "2026-01-01", amount: -100 },
                    { id: 2, date: "2026-01-02", amount: 80, refundOfId: 1 },
                    { id: 3, date: "2026-01-03", amount: 50 },
                ],
            }),
        });

        await expect(useStore.getState().linkRefund(3, 1)).rejects.toThrow(/no longer eligible/);

        expect(useStore.getState().snapshot!.transactions[2]).not.toHaveProperty("refundOfId");
    });

    it("normalizes an uncategorized demo purchase to a null refund category", async () => {
        const current = buildSnapshot({
            transactions: [
                { id: 1, date: "2026-01-01", amount: -100 },
                { id: 2, date: "2026-01-02", amount: 50 },
            ],
        });
        Reflect.deleteProperty(current.transactions[0]!, "categoryId");
        useStore.setState({ snapshot: current });

        await useStore.getState().linkRefund(2, 1);

        expect(useStore.getState().snapshot!.transactions[1]).toMatchObject({
            refundOfId: 1,
            categoryId: null,
        });
    });

    it("edits budgets and transaction category/account optimistically", () => {
        const store = useStore.getState();
        void store.setBudget(2, 2026, 1, 30);
        void store.setBudget(2, 2026, 2, 10);
        store.setTxCategory(1, null);
        store.setTxAccount(1, 9);
        expect(useStore.getState().snapshot!.budgets).toEqual(
            expect.arrayContaining([
                { categoryId: 2, year: 2026, month: 1, amount: 30 },
                { categoryId: 2, year: 2026, month: 2, amount: 10 },
            ]),
        );
        expect(useStore.getState().snapshot!.transactions[0]).toMatchObject({
            categoryId: null,
            accountId: 9,
        });
    });

    it("creates, patches, removes and reconciles accounts", async () => {
        const store = useStore.getState();
        const id = await store.createAccount({ name: "Cash", openingBalance: 20 });
        await store.patchAccount(id, { archived: true });
        await store.deleteAccount(id);
        const result = await store.reconcileAccount(1, 200);
        expect(result.delta).toBe(50);
        expect(useStore.getState().snapshot!.accounts).toHaveLength(1);
        expect(useStore.getState().snapshot!.transactions.at(-1)).toMatchObject({
            amount: 50,
            source: "adjustment",
        });
    });

    it("creates and deletes both legs of a transfer", async () => {
        const store = useStore.getState();
        const transferId = await store.createTransfer({
            fromAccountId: 1,
            toAccountId: 2,
            amount: 25,
            date: "2026-01-02",
            comment: "move",
        });
        expect(
            useStore.getState().snapshot!.transactions.filter((t) => t.transferId === transferId),
        ).toHaveLength(2);
        await store.deleteTransferWithLegs(transferId);
        expect(useStore.getState().snapshot!.transactions).toHaveLength(1);
    });

    it("manages categories and groups locally including a merge and reorder", async () => {
        const store = useStore.getState();
        const category = await store.createCategory({ name: "Rent", groupId: 2 });
        await store.patchCategory(category, { keywords: "home" });
        await store.moveCategory(category, 2, [category, 2, 1]);
        await store.mergeCategory(category, 2);
        const group = await store.createGroup({ name: "Fun", kind: "expense" });
        await store.patchGroup(group, { name: "Joy" });
        await store.reorderGroups([group, 2, 1]);
        await store.deleteGroup(group);
        expect(useStore.getState().snapshot!.categories.map((c) => c.id)).not.toContain(category);
        expect(useStore.getState().snapshot!.groups.map((g) => g.id)).not.toContain(group);
    });

    it("keeps imports inert and rejects unavailable bank sync in the demo", async () => {
        const store = useStore.getState();
        await expect(store.commitImport([])).resolves.toMatchObject({ demo: true });
        await expect(
            store.createConnection({ bank: "tbank", kind: "api", credentials: {} }),
        ).rejects.toThrow(/not available/i);
        await expect(store.updateCredentials(1, {})).rejects.toThrow(/not available/i);
        await expect(store.syncConnection(1)).rejects.toThrow(/not available/i);
        await expect(store.submitConnectionSms(1, "1234")).rejects.toThrow(/not available/i);
        await expect(store.deleteConnection(1)).resolves.toBeUndefined();
        await expect(store.cancelConnectionSync(1)).resolves.toBeUndefined();
    });
});

describe("store remote mutations", () => {
    beforeEach(() => {
        window.history.replaceState({}, "", "/app");
        useStore.setState({ snapshot: snapshot(), toast: null, loading: false });
        // fresh spy per test: the counter below is only meaningful if it starts at 0
        useStore.setState({ load: vi.fn().mockResolvedValue(null) });
    });

    /** Actions that only edit the snapshot must not spend a round trip on `load`. */
    const refreshCount = () => vi.mocked(useStore.getState().load).mock.calls.length;

    it("loads, links and unlinks refunds through the API", async () => {
        const purchase = {
            id: 10,
            date: "2026-01-01",
            amount: -100,
            description: "Shop",
            refundIds: [],
        };
        const refund = { id: 11, date: "2026-01-02", amount: 50, description: "Shop refund" };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [purchase, refund] }) });
        vi.spyOn(api, "refundSuggestions").mockResolvedValue({
            rows: [buildSnapshot({ transactions: [purchase] }).transactions[0]!],
        });
        vi.spyOn(api, "linkRefund").mockResolvedValue({ refundOfId: 10, categoryId: 2 });
        vi.spyOn(api, "unlinkRefund").mockResolvedValue({ categoryId: 2 });

        await expect(useStore.getState().refundSuggestions(11)).resolves.toHaveLength(1);
        await useStore.getState().linkRefund(11, 10);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 11),
        ).toMatchObject({
            refundOfId: 10,
            categoryId: 2,
        });
        await useStore.getState().unlinkRefund(11);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 11),
        ).toMatchObject({
            refundOfId: null,
            categoryId: 2,
        });
    });

    it("updates both sides from the confirmed refund target", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    { id: 10, amount: -100, refundIds: [11] },
                    { id: 11, amount: 50, refundOfId: 10 },
                    { id: 12, amount: -100, refundIds: [] },
                    { id: 13, amount: -25 },
                ],
            }),
        });
        const unrelated = useStore.getState().snapshot?.transactions[3];
        const link = vi
            .spyOn(api, "linkRefund")
            .mockResolvedValue({ refundOfId: 12, categoryId: 3, refundPartId: "confirmed" });
        await useStore.getState().linkRefund(11, 10, "requested");
        expect(link).toHaveBeenCalledWith(11, 10, "requested");
        expect(useStore.getState().snapshot?.transactions).toMatchObject([
            { refundIds: [] },
            { refundOfId: 12, categoryId: 3, refundPartId: "confirmed" },
            { refundIds: [11] },
            { id: 13 },
        ]);
        expect(useStore.getState().snapshot?.transactions[3]).toBe(unrelated);
    });

    it("serializes link and unlink requests for the same refund", async () => {
        const purchase = { id: 10, date: "2026-01-01", amount: -100, refundIds: [] };
        const refund = { id: 11, date: "2026-01-02", amount: 50 };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [purchase, refund] }) });
        let finishLink!: (value: { refundOfId: number; categoryId: number }) => void;
        const link = vi.spyOn(api, "linkRefund").mockReturnValue(
            new Promise((resolve) => {
                finishLink = resolve;
            }),
        );
        const unlink = vi.spyOn(api, "unlinkRefund").mockResolvedValue({ categoryId: 2 });

        const linking = useStore.getState().linkRefund(11, 10);
        await vi.waitFor(() => expect(link).toHaveBeenCalledOnce());
        const unlinking = useStore.getState().unlinkRefund(11);
        expect(unlink).not.toHaveBeenCalled();

        finishLink({ refundOfId: 10, categoryId: 2 });
        await Promise.all([linking, unlinking]);

        expect(unlink).toHaveBeenCalledOnce();
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 11),
        ).toMatchObject({ refundOfId: null, categoryId: 2 });
    });

    it.each(["link", "unlink"])(
        "discards an in-flight %s and queued refund changes after logout",
        async (action) => {
            useStore.setState({
                snapshot: buildSnapshot({
                    transactions: [
                        {
                            id: 10,
                            date: "2026-01-01",
                            amount: -100,
                            categoryId: 2,
                            refundIds: [11],
                        },
                        { id: 11, date: "2026-01-02", amount: 50, categoryId: 2, refundOfId: 10 },
                    ],
                }),
            });
            let finish!: (result: { refundOfId: number; categoryId: number }) => void;
            const response = new Promise<{ refundOfId: number; categoryId: number }>((resolve) => {
                finish = resolve;
            });
            const link = vi.spyOn(api, "linkRefund").mockReturnValue(response);
            const unlink = vi.spyOn(api, "unlinkRefund").mockReturnValue(response);
            const store = useStore.getState();
            const pending = action === "link" ? store.linkRefund(11, 10) : store.unlinkRefund(11);
            await vi.waitFor(() =>
                expect(action === "link" ? link : unlink).toHaveBeenCalledOnce(),
            );
            const queuedLink = store.linkRefund(11, 10);
            const queuedUnlink = store.unlinkRefund(11);
            store.logout();
            const snapshotAfterLogout = useStore.getState().snapshot;
            finish({ refundOfId: 10, categoryId: 3 });
            await Promise.all([pending, queuedLink, queuedUnlink]);
            expect(link).toHaveBeenCalledTimes(action === "link" ? 1 : 0);
            expect(unlink).toHaveBeenCalledTimes(action === "unlink" ? 1 : 0);
            expect(useStore.getState().snapshot).toBe(snapshotAfterLogout);
        },
    );

    it("propagates and rolls back a purchase category on linked refunds", async () => {
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [
                    { id: 10, date: "2026-01-01", amount: -100, categoryId: 2, refundIds: [11] },
                    { id: 11, date: "2026-01-02", amount: 50, categoryId: 2, refundOfId: 10 },
                ],
            }),
        });
        vi.spyOn(api, "patchTx").mockResolvedValueOnce({}).mockRejectedValueOnce(new Error("save"));

        await useStore.getState().updateTransaction(10, { categoryId: 3 });
        expect(
            useStore.getState().snapshot!.transactions.map((transaction) => transaction.categoryId),
        ).toEqual([3, 3]);

        await useStore.getState().updateTransaction(10, { categoryId: 2 });
        expect(
            useStore.getState().snapshot!.transactions.map((transaction) => transaction.categoryId),
        ).toEqual([3, 3]);
    });

    it.each(["new category", "relink", "unlink"])(
        "preserves a refund's %s when an older purchase edit rolls back",
        async (action) => {
            useStore.setState({
                snapshot: buildSnapshot({
                    transactions: [
                        {
                            id: 10,
                            date: "2026-01-01",
                            amount: -100,
                            categoryId: 2,
                            refundIds: [11],
                        },
                        { id: 11, date: "2026-01-02", amount: 50, categoryId: 2, refundOfId: 10 },
                        { id: 12, date: "2026-01-01", amount: -100, categoryId: 3 },
                    ],
                }),
            });
            let rejectEdit!: (error: Error) => void;
            vi.spyOn(api, "patchTx")
                .mockImplementationOnce(() => new Promise((_, reject) => (rejectEdit = reject)))
                .mockResolvedValue({});
            const pending = useStore.getState().updateTransaction(10, { categoryId: 3 });
            let newerEdit: Promise<void> | undefined;
            if (action === "new category") {
                newerEdit = useStore.getState().updateTransaction(10, { categoryId: 4 });
            } else if (action === "relink") {
                vi.spyOn(api, "linkRefund").mockResolvedValue({ refundOfId: 12, categoryId: 3 });
                await useStore.getState().linkRefund(11, 12);
            } else {
                vi.spyOn(api, "unlinkRefund").mockResolvedValue({ categoryId: 3 });
                await useStore.getState().unlinkRefund(11);
            }
            rejectEdit(new Error("older save failed"));
            await Promise.all([pending, newerEdit]);
            const rows = useStore.getState().snapshot!.transactions;
            expect(rows.find((row) => row.id === 10)?.categoryId).toBe(
                action === "new category" ? 4 : 2,
            );
            expect(rows.find((row) => row.id === 11)).toMatchObject({
                categoryId: action === "new category" ? 4 : 3,
                refundOfId: action === "new category" ? 10 : action === "relink" ? 12 : null,
            });
        },
    );

    it("repairs refund links when deletion rolls back", async () => {
        const purchase = { id: 10, date: "2026-01-01", amount: -100, refundIds: [11] };
        const refund = { id: 11, date: "2026-01-02", amount: 50, refundOfId: 10 };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [purchase, refund] }) });
        vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));

        await expect(useStore.getState().deleteTransaction(10)).resolves.toBe(false);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 11),
        ).toMatchObject({
            refundOfId: 10,
        });
        await expect(useStore.getState().deleteTransaction(11)).resolves.toBe(false);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 10)?.refundIds,
        ).toContain(11);
    });

    it("keeps hidden refund relationships in sync", async () => {
        const refund = { id: 11, date: "2026-01-02", amount: 50, refundOfId: 10 };
        const hiddenPurchase = buildSnapshot({
            transactions: [
                {
                    id: 10,
                    date: "2026-01-01",
                    amount: -100,
                    refundIds: [11],
                    hidden: true,
                },
            ],
        }).transactions[0]!;
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [refund] }),
            hiddenTx: [hiddenPurchase],
        });
        vi.spyOn(api, "unlinkRefund").mockResolvedValue({ categoryId: null });

        await useStore.getState().unlinkRefund(11);

        expect(useStore.getState().hiddenTx![0]).toMatchObject({ id: 10, refundIds: [] });
    });

    it("preserves a newer refund link when deletion rolls back", async () => {
        const purchase = { id: 10, date: "2026-01-01", amount: -100, refundIds: [11] };
        const other = { id: 12, date: "2026-01-01", amount: -100, refundIds: [] };
        const refund = { id: 11, date: "2026-01-02", amount: 50, refundOfId: 10 };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [purchase, other, refund] }) });
        let failDelete!: (error: Error) => void;
        vi.spyOn(api, "deleteTx").mockReturnValue(
            new Promise((_, reject) => {
                failDelete = reject;
            }),
        );
        vi.spyOn(api, "linkRefund").mockResolvedValue({ refundOfId: 12, categoryId: null });

        const deleting = useStore.getState().deleteTransaction(10);
        await useStore.getState().linkRefund(11, 12);
        failDelete(new Error("offline"));
        await expect(deleting).resolves.toBe(false);

        const rows = useStore.getState().snapshot!.transactions;
        expect(rows.find((row) => row.id === 11)).toMatchObject({ refundOfId: 12 });
        expect(rows.find((row) => row.id === 12)).toMatchObject({ refundIds: [11] });
        expect(rows.find((row) => row.id === 10)).toMatchObject({ refundIds: [] });
    });

    it("clears both sides of refund links while deletion is pending", async () => {
        const purchase = { id: 10, date: "2026-01-01", amount: -100, refundIds: [11] };
        const refund = { id: 11, date: "2026-01-02", amount: 50, refundOfId: 10 };
        const otherRefund = { id: 12, date: "2026-01-03", amount: 20, refundOfId: 99 };
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [purchase, refund, otherRefund] }),
        });
        vi.spyOn(api, "deleteTx").mockResolvedValue({});

        await expect(useStore.getState().deleteTransaction(10)).resolves.toBe(true);
        expect(useStore.getState().snapshot!.transactions).toEqual(
            expect.arrayContaining([
                expect.objectContaining({ id: 11, refundOfId: null }),
                expect.objectContaining({ id: 12, refundOfId: 99 }),
            ]),
        );
    });

    it("restores a deleted refund when its purchase omitted refundIds", async () => {
        const purchase = { id: 10, date: "2026-01-01", amount: -100 };
        const refund = { id: 11, date: "2026-01-02", amount: 50, refundOfId: 10 };
        useStore.setState({ snapshot: buildSnapshot({ transactions: [purchase, refund] }) });
        vi.spyOn(api, "deleteTx").mockRejectedValue(new Error("offline"));

        await expect(useStore.getState().deleteTransaction(11)).resolves.toBe(false);

        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 10)?.refundIds,
        ).toEqual([11]);
    });

    it("sends account edits to their own endpoints and adopts the server id", async () => {
        const createAccount = vi.spyOn(api, "createAccount").mockResolvedValue({ id: 4 });
        const patchAccount = vi.spyOn(api, "patchAccount").mockResolvedValue({});
        const deleteAccount = vi.spyOn(api, "deleteAccount").mockResolvedValue({});
        const s = useStore.getState();

        const id = await s.createAccount({ name: "Cash", openingBalance: 20 });
        expect(id).toBe(4);
        expect(createAccount).toHaveBeenCalledExactlyOnceWith({ name: "Cash", openingBalance: 20 });
        expect(useStore.getState().snapshot!.accounts.at(-1)).toMatchObject({
            id: 4,
            name: "Cash",
            openingBalance: 20,
        });

        await s.patchAccount(4, { name: "Cash 2" });
        expect(patchAccount).toHaveBeenCalledExactlyOnceWith(4, { name: "Cash 2" });

        await s.deleteAccount(4, 1);
        expect(deleteAccount).toHaveBeenCalledExactlyOnceWith(4, 1);
        expect(useStore.getState().snapshot!.accounts.map((a) => a.id)).toEqual([1]);
        expect(refreshCount()).toBe(0);
    });

    it("sends budget switches with history to the server and only applies accepted edits", async () => {
        const patch = vi.spyOn(api, "patchAccount").mockResolvedValue({});
        const store = useStore.getState();
        await store.patchAccount(1, { offBudget: true });
        expect(patch).toHaveBeenCalledExactlyOnceWith(1, { offBudget: true });
        expect(useStore.getState().snapshot!.accounts[0]?.offBudget).toBe(true);
        patch.mockRejectedValue(new Error("Refunds cannot cross the budget boundary"));
        await expect(store.patchAccount(1, { offBudget: false })).rejects.toThrow(/Refunds/);
        expect(useStore.getState().snapshot!.accounts[0]?.offBudget).toBe(true);
    });

    it("loads remote reconciliation receipts for the selected account", async () => {
        const history = vi.spyOn(api, "reconcileHistory").mockResolvedValue([]);
        expect(await useStore.getState().reconcileHistory(42)).toEqual([]);
        expect(history).toHaveBeenCalledExactlyOnceWith(42);
    });

    it("reloads after a reconcile and returns the server delta", async () => {
        const reconcile = vi.spyOn(api, "reconcileAccount").mockResolvedValue({ delta: 5 });
        const result = await useStore.getState().reconcileAccount(1, 100);
        expect(reconcile).toHaveBeenCalledExactlyOnceWith(1, 100);
        expect(result).toEqual({ delta: 5 });
        expect(refreshCount()).toBe(1);
    });

    it("reloads after creating a transfer but deletes one locally", async () => {
        const create = vi.spyOn(api, "createTransfer").mockResolvedValue({ transferId: "t-9" });
        const remove = vi.spyOn(api, "deleteTransferWithLegs").mockResolvedValue({ deleted: 2 });
        const body = { fromAccountId: 1, toAccountId: 2, amount: 25, date: "2026-01-02" };

        const transferId = await useStore.getState().createTransfer(body);
        expect(create).toHaveBeenCalledExactlyOnceWith(body);
        expect(transferId).toBe("t-9");
        expect(refreshCount()).toBe(1);

        await useStore.getState().deleteTransferWithLegs("t-9");
        expect(remove).toHaveBeenCalledExactlyOnceWith("t-9");
        expect(refreshCount()).toBe(1);
    });

    it("removes a transfer leg loaded while deletion is pending", async () => {
        let finishDelete: ((result: { deleted: number }) => void) | undefined;
        vi.spyOn(api, "deleteTransferWithLegs").mockReturnValue(
            new Promise((resolve) => {
                finishDelete = resolve;
            }),
        );
        useStore.setState((state) => ({
            snapshot: {
                ...state.snapshot!,
                transactions: state.snapshot!.transactions.map((row) => ({
                    ...row,
                    transferId: "t-9",
                })),
                transfers: [{ id: "t-9", outTxId: 1, inTxId: 1, origin: "manual", note: "" }],
            },
        }));

        const deleting = useStore.getState().deleteTransferWithLegs("t-9");
        useStore.setState((state) => ({
            snapshot: {
                ...state.snapshot!,
                transactions: [
                    ...state.snapshot!.transactions,
                    { ...state.snapshot!.transactions[0]!, id: 99, transferId: "t-9" },
                ],
            },
        }));
        finishDelete?.({ deleted: 2 });
        await deleting;

        expect(
            useStore.getState().snapshot!.transactions.some((row) => row.transferId === "t-9"),
        ).toBe(false);
    });

    it("updates the server total and restarts only an active fill after transfer deletion", async () => {
        vi.spyOn(api, "deleteTransferWithLegs").mockResolvedValue({ deleted: 2 });
        const fill = vi.fn().mockResolvedValue(undefined);
        const transferRows = [
            { ...snapshot().transactions[0]!, id: 10, transferId: "t-9" },
            { ...snapshot().transactions[0]!, id: 11, transferId: "t-9" },
        ];
        useStore.setState({
            snapshot: {
                ...snapshot(),
                transactions: [...snapshot().transactions, ...transferRows],
                transactionsTotal: 7,
                transfers: [{ id: "t-9", outTxId: 10, inTxId: 11, origin: "manual", note: "" }],
            },
            fillTransactions: fill,
            txProgress: { loaded: 3, total: 7 },
        });

        await useStore.getState().deleteTransferWithLegs("t-9");

        expect(useStore.getState().snapshot!.transactionsTotal).toBe(5);
        expect(fill).toHaveBeenCalledOnce();

        useStore.setState((state) => ({
            snapshot: {
                ...state.snapshot!,
                transactions: [...state.snapshot!.transactions, ...transferRows],
                transfers: [{ id: "t-10", outTxId: 10, inTxId: 11, origin: "manual", note: "" }],
            },
            txProgress: null,
        }));
        await useStore.getState().deleteTransferWithLegs("t-10");

        expect(fill).toHaveBeenCalledOnce();
    });

    it("sends category edits to their own endpoints without refreshing", async () => {
        const create = vi.spyOn(api, "createCategory").mockResolvedValue({ id: 5 });
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        const remove = vi.spyOn(api, "deleteCategory").mockResolvedValue({});
        const merge = vi.spyOn(api, "mergeCategory").mockResolvedValue({});
        const s = useStore.getState();

        const id = await s.createCategory({ name: "Rent", groupId: 2 });
        expect(id).toBe(5);
        expect(create).toHaveBeenCalledExactlyOnceWith({ name: "Rent", groupId: 2 });

        await s.patchCategory(2, { name: "Food 2" });
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { name: "Food 2" });

        await s.mergeCategory(5, 2);
        expect(merge).toHaveBeenCalledExactlyOnceWith(5, 2);

        await s.deleteCategory(2);
        expect(remove).toHaveBeenCalledExactlyOnceWith(2);
        expect(useStore.getState().snapshot!.categories.map((c) => c.id)).toEqual([1]);
        expect(refreshCount()).toBe(0);
    });

    it("persists a cross-group move as a group patch plus a global reorder", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        const reorder = vi.spyOn(api, "reorderCategories").mockResolvedValue({});

        await useStore.getState().moveCategory(2, 1, [2, 1]);
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { groupId: 1 });
        expect(reorder).toHaveBeenCalledExactlyOnceWith([2, 1]);

        // same group: only the order travels
        await useStore.getState().moveCategory(2, 1, [1, 2]);
        expect(patch).toHaveBeenCalledTimes(1);
        expect(reorder).toHaveBeenLastCalledWith([1, 2]);
        expect(refreshCount()).toBe(0);
    });

    it("reloads and warns when persisting a move fails", async () => {
        vi.spyOn(api, "patchCategory").mockResolvedValue({});
        vi.spyOn(api, "reorderCategories").mockRejectedValue(new Error("offline"));

        await expect(useStore.getState().moveCategory(2, 2, [2, 1])).rejects.toThrow("offline");
        expect(useStore.getState().toast).toMatchObject({
            title: "Failed to move category",
            theme: "danger",
        });
        expect(refreshCount()).toBe(1);
    });

    it("sends group edits to their own endpoints without refreshing", async () => {
        const create = vi.spyOn(api, "createGroup").mockResolvedValue({ id: 6 });
        const patch = vi.spyOn(api, "patchGroup").mockResolvedValue({});
        const remove = vi.spyOn(api, "deleteGroup").mockResolvedValue({});
        const reorder = vi.spyOn(api, "reorderGroups").mockResolvedValue({});
        const s = useStore.getState();

        const id = await s.createGroup({ name: "Fun", kind: "expense" });
        expect(id).toBe(6);
        expect(create).toHaveBeenCalledExactlyOnceWith({ name: "Fun", kind: "expense" });

        await s.patchGroup(2, { name: "Home 2" });
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { name: "Home 2" });

        await s.reorderGroups([6, 2, 1]);
        expect(reorder).toHaveBeenCalledExactlyOnceWith([6, 2, 1]);
        expect(useStore.getState().snapshot!.groups.find((g) => g.id === 2)!.sort).toBe(2);

        await s.deleteGroup(6);
        expect(remove).toHaveBeenCalledExactlyOnceWith(6);
        expect(useStore.getState().snapshot!.groups.map((g) => g.id)).toEqual([1, 2]);
        expect(refreshCount()).toBe(0);
    });

    it("reloads and warns when persisting a group reorder fails", async () => {
        vi.spyOn(api, "reorderGroups").mockRejectedValue(new Error("offline"));
        await useStore.getState().reorderGroups([2, 1]);
        await vi.waitFor(() => expect(refreshCount()).toBe(1));
        expect(useStore.getState().toast).toMatchObject({
            title: "Failed to reorder groups",
            theme: "danger",
        });
    });

    it("commits an import and reloads with the server result", async () => {
        const commit = vi.spyOn(api, "importCommit").mockResolvedValue({ inserted: 1 });
        const rows = [
            {
                date: "2026-01-01",
                amount: -5,
                description: "Groceries",
                categoryId: null,
                accountId: null,
            },
        ];
        await expect(useStore.getState().commitImport(rows)).resolves.toEqual({ inserted: 1 });
        expect(commit).toHaveBeenCalledExactlyOnceWith(rows);
        expect(refreshCount()).toBe(1);
    });

    it("updates FNS credentials on the existing connection and reloads", async () => {
        const update = vi.spyOn(api, "updateCredentials").mockResolvedValue({ id: 7 });
        const login = { phone: "+70000000000", consent: "yes" };
        await expect(useStore.getState().updateCredentials(7, login)).resolves.toEqual({ id: 7 });
        expect(update).toHaveBeenCalledExactlyOnceWith(7, login);
        expect(refreshCount()).toBe(1);
    });

    it("reloads after every bank-connection call", async () => {
        const create = vi.spyOn(api, "createConnection").mockResolvedValue({ id: 7 });
        const remove = vi.spyOn(api, "deleteConnection").mockResolvedValue({ deleted: 7 });
        const sync = vi.spyOn(api, "syncConnection").mockResolvedValue({ status: "sms" });
        const sms = vi.spyOn(api, "submitConnectionSms").mockResolvedValue({ status: "ok" });
        const cancel = vi.spyOn(api, "cancelConnectionSync").mockResolvedValue({ cancelled: 7 });
        const s = useStore.getState();

        const connection = { bank: "tbank", kind: "api", credentials: {} };
        await expect(s.createConnection(connection)).resolves.toEqual({ id: 7 });
        expect(create).toHaveBeenCalledExactlyOnceWith(connection);
        expect(refreshCount()).toBe(1);

        await expect(s.syncConnection(7)).resolves.toEqual({ status: "sms" });
        expect(sync).toHaveBeenCalledExactlyOnceWith(7);
        expect(refreshCount()).toBe(2);

        await expect(s.submitConnectionSms(7, "1234")).resolves.toEqual({ status: "ok" });
        expect(sms).toHaveBeenCalledExactlyOnceWith(7, "1234");
        expect(refreshCount()).toBe(3);

        await s.cancelConnectionSync(7);
        expect(cancel).toHaveBeenCalledExactlyOnceWith(7);
        expect(refreshCount()).toBe(4);
        for (const call of [2, 3, 4])
            expect(s.load).toHaveBeenNthCalledWith(call, { preserveView: true });

        await s.deleteConnection(7);
        expect(remove).toHaveBeenCalledExactlyOnceWith(7);
        expect(refreshCount()).toBe(5);
    });
});

it("limits demo refund choices to the exact parts with remaining capacity", async () => {
    const parts = [
        { id: 1, uid: "small", categoryId: 2, amount: -100, comment: "" },
        { id: 2, uid: "large", categoryId: 3, amount: -900, comment: "" },
    ];
    useStore.setState({
        snapshot: buildSnapshot({
            transactions: [
                { id: 1, date: "2026-01-01", amount: -1000, description: "Shop", splits: parts },
                { id: 2, date: "2026-01-02", amount: 500, description: "Shop refund" },
            ],
        }),
    });
    const store = useStore.getState();
    const choices = await store.refundSuggestions(2);
    expect(choices[0]?.splits).toEqual([parts[1]]);
    await store.linkRefund(2, 1, "large");
    expect(useStore.getState().snapshot?.transactions[1]).toMatchObject({
        refundPartId: "large",
        categoryId: 3,
    });
});

it("keeps demo refund capacity scoped to date, currency, transfer status and target", async () => {
    const ledger = buildSnapshot({
        accounts: [
            { id: 1, currency: "RUB" },
            { id: 2, currency: "USD" },
        ],
        transactions: [
            { id: 1, date: "2026-02-01", accountId: 1, amount: -100, description: "Cafe" },
            { id: 2, date: "2026-02-01", accountId: 1, amount: 30, description: "Cafe refund" },
            { id: 3, date: "2026-02-02", accountId: 1, amount: -100, description: "Cafe" },
            { id: 4, date: "2026-01-01", accountId: 2, amount: -100, description: "Cafe" },
            {
                id: 5,
                date: "2026-01-01",
                accountId: 1,
                amount: -100,
                description: "Cafe",
                transferId: "pair",
            },
            { id: 6, date: "2026-01-01", accountId: 1, amount: -30, description: "Bar" },
            { id: 7, date: "2026-01-20", accountId: 1, amount: -300, description: "Shop" },
            {
                id: 8,
                date: "2026-02-01",
                accountId: 1,
                amount: 80,
                description: "Cafe refund",
                refundOfId: 1,
            },
            {
                id: 9,
                date: "2026-02-01",
                accountId: 1,
                amount: 30,
                description: "Cafe",
                transferId: "peer",
            },
            {
                id: 10,
                date: "2026-02-01",
                accountId: 1,
                amount: 30,
                description: "Cafe",
                splits: [{ id: 1, categoryId: 1, amount: 30, comment: "" }],
            },
        ],
    });
    useStore.setState({ snapshot: ledger });
    const store = useStore.getState();
    expect((await store.refundSuggestions(2)).map((t) => t.id)).toEqual([6]);
    expect((await store.refundSuggestions(2, true)).map((t) => t.id)).toEqual([7, 6]);
    expect((await store.refundSuggestions(8, true)).map((t) => t.id)).toEqual([7, 1]);
    for (const id of [9, 10]) {
        await expect(store.linkRefund(id, 7)).rejects.toThrow(/no longer eligible/);
        expect(
            useStore.getState().snapshot?.transactions.find((t) => t.id === id)?.refundOfId,
        ).toBeUndefined();
    }
});

it("retains the exact split credit reservation when suggesting a second refund", async () => {
    const parts = [
        { id: 1, uid: "A", categoryId: 2, amount: -100, comment: "" },
        { id: 2, uid: "B", categoryId: 3, amount: -100, comment: "" },
    ];
    const ledger = buildSnapshot({
        transactions: [
            { id: 1, amount: -200, description: "Shop", splits: parts, date: "2026-01-01" },
            { id: 2, amount: 70, refundOfId: 1, refundPartId: "A", date: "2026-01-02" },
            { id: 3, amount: 50, description: "Shop refund", date: "2026-01-03" },
            { id: 4, amount: -50, description: "Other", date: "2026-01-02", splits: [] },
        ],
    });
    useStore.setState({ snapshot: ledger });
    const suggestions = await useStore.getState().refundSuggestions(3);
    expect(suggestions.map((t) => t.id)).toEqual([4, 1]);
    expect(suggestions[1]?.splits).toEqual([parts[1]]);
});

it("declines stale and fully reserved split choices without changing the existing link", async () => {
    const ledger = buildSnapshot({
        transactions: [
            {
                id: 1,
                date: "2026-03-01",
                amount: -100,
                splits: [{ id: 7, uid: "used", categoryId: 2, amount: -100, comment: "" }],
            },
            { id: 2, date: "2026-03-02", amount: 100, refundOfId: 1, refundPartId: "used" },
            { id: 3, date: "2026-03-01", amount: -200, categoryId: 3 },
            { id: 4, date: "2026-03-03", amount: 50, refundOfId: 3, categoryId: 3 },
        ],
    });
    useStore.setState({ snapshot: ledger });
    const store = useStore.getState();
    await expect(store.linkRefund(4, 1, "removed")).rejects.toThrow("Split part no longer exists");
    await expect(store.linkRefund(4, 1, "used")).rejects.toThrow(/no longer eligible/);
    await expect(store.linkRefund(4, 3, "removed")).rejects.toThrow("Split part no longer exists");
    await expect(store.linkRefund(4, 999)).rejects.toThrow("Purchase no longer exists");
    await expect(store.linkRefund(999, 1)).rejects.toThrow("Refund transaction no longer exists");
    expect(useStore.getState().snapshot).toBe(ledger);
});

it("does not suggest unrelated purchases when both merchant keys are empty", async () => {
    useStore.setState({
        snapshot: buildSnapshot({
            transactions: [
                { id: 1, date: "2026-01-01", description: "", amount: -100 },
                { id: 2, date: "2026-01-02", description: "", amount: 50 },
            ],
        }),
    });
    expect(await useStore.getState().refundSuggestions(2)).toEqual([]);
    expect(await useStore.getState().refundSuggestions(2, true)).toHaveLength(1);
});
