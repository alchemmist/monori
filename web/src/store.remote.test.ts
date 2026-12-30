import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { buildSnapshot } from "./test/render.js";

const base = () =>
    buildSnapshot({
        accounts: [{ id: 1, name: "Card", openingBalance: 100, archived: false, sort: 1 }],
        groups: [{ id: 2, name: "Home", kind: "expense", sort: 2 }],
        categories: [
            { id: 4, groupId: 2, name: "Food", keywords: "shop", sort: 2, archived: false },
        ],
        budgets: [{ categoryId: 4, year: 2026, month: 1, amount: 20 }],
        transactions: [
            {
                id: 2,
                date: "2026-01-01",
                amount: 50,
                accountId: 1,
                categoryId: 4,
                transferId: null,
            },
        ],
        connections: [],
    });

const snap = () => useStore.getState().snapshot!;

beforeEach(() => {
    window.history.replaceState({}, "", "/app");
    useStore.setState({ snapshot: base(), toast: null, loading: false });
    useStore.setState({ load: vi.fn().mockResolvedValue(null) });
});

afterEach(() => {
    window.history.replaceState({}, "", "/");
    vi.restoreAllMocks();
});

it("reloads only when background dispatch returns an immediate result", async () => {
    const run = {
        runId: "saved",
        stage: "running",
        sourceCount: 1,
        committedSources: 0,
        inserted: 0,
        skipped: 0,
    } as const;
    const done = { status: "connected", inserted: 2, skipped: 0 } as const;
    const send = vi
        .spyOn(api, "backgroundSync")
        .mockResolvedValueOnce(run)
        .mockResolvedValueOnce(done);
    const { backgroundSync, load } = useStore.getState();
    const request = { runId: run.runId };
    expect(await backgroundSync(7, request)).toEqual(run);
    expect(load).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledWith(7, request);
    expect(await backgroundSync(7, request)).toEqual(done);
    expect(load).toHaveBeenCalledExactlyOnceWith({ preserveView: true });
    window.history.replaceState({}, "", "/demo");
    await expect(backgroundSync(7, request)).rejects.toThrow(/not available/);
    expect(send).toHaveBeenCalledTimes(2);
});

it("delivers bank challenges before refreshing the ledger", async () => {
    const question = { status: "awaiting_sms" } as const;
    vi.spyOn(api, "syncConnection").mockResolvedValue(question);
    vi.spyOn(api, "submitConnectionSms").mockResolvedValue(question);
    vi.spyOn(api, "backgroundSync").mockResolvedValue(question);
    const store = useStore.getState();
    expect(await store.syncConnection(7)).toEqual(question);
    expect(await store.submitConnectionSms(7, "0000")).toEqual(question);
    expect(await store.backgroundSync(7, { runId: "saved" })).toEqual(question);
    expect(store.load).not.toHaveBeenCalled();
});

it("reports failed refreshes separately from successful bank requests", async () => {
    const done = { status: "connected", inserted: 2, skipped: 0 } as const;
    vi.spyOn(api, "syncConnection").mockResolvedValue(done);
    vi.spyOn(api, "submitConnectionSms").mockResolvedValue(done);
    vi.spyOn(api, "backgroundSync").mockResolvedValue(done);
    vi.spyOn(api, "cancelConnectionSync").mockResolvedValue({ cancelled: 7 });
    const store = useStore.getState();
    const notify = vi.spyOn(store, "notify");
    await store.syncConnection(7);
    expect(notify).not.toHaveBeenCalled();
    vi.mocked(store.load).mockResolvedValue("View changed.");
    expect(await store.syncConnection(7)).toEqual(done);
    expect(await store.submitConnectionSms(7, "0000")).toEqual(done);
    expect(await store.backgroundSync(7, { runId: "saved" })).toEqual(done);
    await store.cancelConnectionSync(7, "saved");
    expect(notify).toHaveBeenCalledTimes(4);
    expect(notify).toHaveBeenCalledWith({
        title: "Bank request succeeded, but refresh failed",
        theme: "warning",
        content: "View changed. Reload the page to refresh transactions and balances.",
    });
    expect(useStore.getState().snapshot).toBe(store.snapshot);
});

describe("optimistic edits outside the demo", () => {
    it("persists a budget cell with its exact coordinates", async () => {
        const put = vi.spyOn(api, "putBudget").mockResolvedValue({});
        await useStore.getState().setBudget(4, 2026, 1, 35);
        expect(put).toHaveBeenCalledExactlyOnceWith({
            categoryId: 4,
            year: 2026,
            month: 1,
            amount: 35,
            expectedAmount: 20,
        });
        expect(snap().budgets).toEqual([{ categoryId: 4, year: 2026, month: 1, amount: 35 }]);
    });

    it("rolls back an optimistic budget when the save fails", async () => {
        vi.spyOn(api, "putBudget").mockRejectedValue(new Error("offline"));
        await expect(useStore.getState().setBudget(4, 2026, 1, 35)).rejects.toThrow("offline");
        await vi.waitFor(() => expect(useStore.getState().toast).not.toBeNull());
        expect(useStore.getState().toast).toEqual({
            title: "Failed to save budget",
            theme: "danger",
            content: "Error: offline",
        });
        expect(snap().budgets).toEqual([{ categoryId: 4, year: 2026, month: 1, amount: 20 }]);
    });

    it("restores the confirmed budget after consecutive failures", async () => {
        vi.spyOn(api, "putBudget").mockRejectedValue(new Error("offline"));

        const first = useStore.getState().setBudget(4, 2026, 1, 35);
        const second = useStore.getState().setBudget(4, 2026, 1, 45);

        await expect(first).rejects.toThrow("offline");
        await expect(second).rejects.toThrow("offline");
        expect(snap().budgets).toEqual([{ categoryId: 4, year: 2026, month: 1, amount: 20 }]);
    });

    it("sends a category retag and maps an unfiled row to category zero", async () => {
        const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
        useStore.getState().setTxCategory(2, 9);
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { categoryId: 9 });

        useStore.getState().setTxCategory(2, null);
        await vi.waitFor(() => expect(patch).toHaveBeenLastCalledWith(2, { categoryId: 0 }));
        expect(snap().transactions[0]!.categoryId).toBeNull();
    });

    it("warns when a category retag fails to persist", async () => {
        vi.spyOn(api, "patchTx").mockRejectedValue(new Error("offline"));
        useStore.getState().setTxCategory(2, 9);
        await vi.waitFor(() => expect(useStore.getState().toast).not.toBeNull());
        expect(useStore.getState().toast).toEqual({
            title: "Failed to update transaction",
            theme: "danger",
            content: "Error: offline",
        });
        expect(snap().transactions[0]!.categoryId).toBe(4);
    });

    it("sends an account move for the transaction", async () => {
        const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});
        useStore.getState().setTxAccount(2, 5);
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { accountId: 5 });
        expect(snap().transactions[0]!.accountId).toBe(5);
    });

    it("warns when an account move fails to persist", async () => {
        vi.spyOn(api, "patchTx").mockRejectedValue(new Error("offline"));
        useStore.getState().setTxAccount(2, 5);
        await vi.waitFor(() => expect(useStore.getState().toast).not.toBeNull());
        expect(useStore.getState().toast).toEqual({
            title: "Failed to update transaction",
            theme: "danger",
            content: "Error: offline",
        });
        expect(snap().transactions[0]!.accountId).toBe(1);
    });
});

describe("server ids and defaults outside the demo", () => {
    it("keeps the server account id rather than deriving one locally", async () => {
        vi.spyOn(api, "createAccount").mockResolvedValue({ id: 77 });
        const id = await useStore.getState().createAccount({ name: "Cash" });
        expect(id).toBe(77);
        expect(snap().accounts.at(-1)).toMatchObject({ id: 77, name: "Cash", currency: "RUB" });
    });

    it("keeps the server category id rather than deriving one locally", async () => {
        vi.spyOn(api, "createCategory").mockResolvedValue({ id: 88 });
        const id = await useStore.getState().createCategory({ name: "Rent", groupId: 2 });
        expect(id).toBe(88);
        expect(snap().categories.at(-1)).toMatchObject({ id: 88, keywords: "" });
    });

    it("keeps the server group id rather than deriving one locally", async () => {
        vi.spyOn(api, "createGroup").mockResolvedValue({ id: 99 });
        const id = await useStore.getState().createGroup({ name: "Fun", kind: "expense" });
        expect(id).toBe(99);
        expect(snap().groups.at(-1)).toEqual({ id: 99, name: "Fun", kind: "expense", sort: 1e9 });
    });
});

describe("deletes reach the server before the snapshot is trimmed", () => {
    it("deletes a category on the server and unfiles its rows locally", async () => {
        const remove = vi.spyOn(api, "deleteCategory").mockResolvedValue({});
        await useStore.getState().deleteCategory(4);
        expect(remove).toHaveBeenCalledExactlyOnceWith(4);
        expect(snap().categories).toEqual([]);
        expect(snap().budgets).toEqual([]);
        expect(snap().transactions[0]!.categoryId).toBeNull();
    });

    it("leaves the snapshot untouched when the server refuses the delete", async () => {
        vi.spyOn(api, "deleteCategory").mockRejectedValue(new Error("in use"));
        await expect(useStore.getState().deleteCategory(4)).rejects.toThrow("in use");
        expect(snap().categories).toEqual(base().categories);
        expect(snap().budgets).toEqual(base().budgets);
    });

    it("leaves the accounts untouched when the server refuses the delete", async () => {
        vi.spyOn(api, "deleteAccount").mockRejectedValue(new Error("in use"));
        await expect(useStore.getState().deleteAccount(1, 2)).rejects.toThrow("in use");
        expect(snap().accounts).toEqual(base().accounts);
    });

    it("leaves the groups untouched when the server refuses the delete", async () => {
        vi.spyOn(api, "deleteGroup").mockRejectedValue(new Error("in use"));
        await expect(useStore.getState().deleteGroup(2)).rejects.toThrow("in use");
        expect(snap().groups).toEqual(base().groups);
    });

    it("leaves the transfer legs in place when the server refuses the delete", async () => {
        vi.spyOn(api, "deleteTransferWithLegs").mockRejectedValue(new Error("gone"));
        await expect(useStore.getState().deleteTransferWithLegs("t-1")).rejects.toThrow("gone");
        expect(snap().transactions).toEqual(base().transactions);
    });
});

describe("remote category edits with stale saved transfer categories", () => {
    beforeEach(() => {
        useStore.setState({ snapshot: buildSnapshot({ transfers: [{ outCategoryId: 2 }] }) });
    });

    it.each([{ goalTarget: 100 }, { goalStatus: "active" }, { goalTargetDate: "2027-01-01" }])(
        "clears partial goal metadata %j only when leaving the goal group",
        async (fields) => {
            const snapshot = buildSnapshot();
            snapshot.groups.push({ id: 9, name: "Goals", kind: "goal", sort: 9 });
            const category = snapshot.categories.find((c) => c.id === 2)!;
            Object.assign(category, fields, { groupId: 9 });
            useStore.setState({ snapshot });
            vi.spyOn(api, "patchCategory").mockResolvedValue({});
            await useStore.getState().patchCategory(2, { name: "Trip" });
            expect(snap().categories.find((c) => c.id === 2)).toMatchObject(fields);
            await useStore.getState().patchCategory(2, { groupId: 2 });
            expect(snap().categories.find((c) => c.id === 2)).toMatchObject({
                goalTarget: null,
                goalTargetDate: null,
                goalStatus: null,
            });
        },
    );

    it("applies a group change accepted by the server", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        await useStore.getState().patchCategory(2, { groupId: 1 });
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { groupId: 1 });
        expect(snap().categories.find((c) => c.id === 2)?.groupId).toBe(1);
    });

    it("submits a cross-direction drop for server validation", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        const reorder = vi.spyOn(api, "reorderCategories").mockResolvedValue({});
        await useStore.getState().moveCategory(2, 1, [2, 1, 3]);
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { groupId: 1 });
        expect(reorder).toHaveBeenCalledExactlyOnceWith([2, 1, 3]);
        expect(snap().categories.find((c) => c.id === 2)).toMatchObject({ groupId: 1, sort: 1 });
    });

    it("applies a merge accepted by the server", async () => {
        const merge = vi.spyOn(api, "mergeCategory").mockResolvedValue({});
        await useStore.getState().mergeCategory(2, 1);
        expect(merge).toHaveBeenCalledExactlyOnceWith(2, 1);
        expect(snap().categories.map((c) => c.id)).toEqual([1, 3]);
    });

    it("applies a group kind accepted by the server", async () => {
        const patch = vi.spyOn(api, "patchGroup").mockResolvedValue({});
        await useStore.getState().patchGroup(2, { kind: "income" });
        expect(patch).toHaveBeenCalledExactlyOnceWith(2, { kind: "income" });
        expect(snap().groups.find((g) => g.id === 2)?.kind).toBe("income");
    });
});

describe("moveCategory outside the demo", () => {
    it("moves a category into goals with its target in one patch", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        const reorder = vi.spyOn(api, "reorderCategories").mockResolvedValue({});
        const goal = { goalTarget: 750000, goalTargetDate: "2027-06-01" };

        useStore.setState((state) => ({
            snapshot: {
                ...state.snapshot!,
                categories: [
                    ...state.snapshot!.categories,
                    { id: 5, groupId: 2, name: "Rent", keywords: "", sort: 2, archived: false },
                ],
            },
        }));

        await useStore.getState().moveCategory(4, 3, [4, 5], goal);

        expect(patch).toHaveBeenCalledExactlyOnceWith(4, { groupId: 3, ...goal });
        expect(reorder).toHaveBeenCalledExactlyOnceWith([4, 5]);
        expect(snap().categories[0]).toMatchObject({ groupId: 3, ...goal });
        expect(snap().categories[1]).not.toMatchObject(goal);
    });

    it("skips the group patch when the card stays in its group", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        const reorder = vi.spyOn(api, "reorderCategories").mockResolvedValue({});
        await useStore.getState().moveCategory(4, 2, [4]);
        expect(patch).not.toHaveBeenCalled();
        expect(reorder).toHaveBeenCalledExactlyOnceWith([4]);
    });

    it("persists target changes when the card stays in its group", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        vi.spyOn(api, "reorderCategories").mockResolvedValue({});
        const goal = { goalTarget: 750000, goalTargetDate: "2027-06-01" };

        await useStore.getState().moveCategory(4, 2, [4], goal);

        expect(patch).toHaveBeenCalledExactlyOnceWith(4, goal);
        expect(snap().categories[0]).toMatchObject(goal);
    });

    it("skips the group patch when the dragged id is not in the snapshot", async () => {
        const patch = vi.spyOn(api, "patchCategory").mockResolvedValue({});
        vi.spyOn(api, "reorderCategories").mockResolvedValue({});
        await useStore.getState().moveCategory(404, 1, [4]);
        expect(patch).not.toHaveBeenCalled();
        expect(snap().categories[0]!.groupId).toBe(2);
    });
});
