import { afterEach, beforeEach, expect, it } from "vitest";
import { useStore } from "./store.js";
import { buildSnapshot } from "./test/render.js";
import { computeRange } from "./engine/budget.js";

beforeEach(() => {
    window.history.replaceState({}, "", "/demo");
    useStore.setState({
        hiddenTx: null,
        snapshot: buildSnapshot({
            accounts: [
                { id: 1, type: "savings", openingBalance: 5000, openingDate: "2026-01-01" },
                {
                    id: 2,
                    type: "savings",
                    offBudget: true,
                    openingBalance: 10000,
                    openingDate: "2026-01-01",
                },
            ],
            groups: [
                { id: 1, kind: "income" },
                { id: 2, kind: "expense" },
                { id: 3, kind: "goal" },
            ],
            categories: [
                { id: 1, groupId: 1 },
                { id: 2, groupId: 2 },
                { id: 3, groupId: 3 },
            ],
            budgets: [{ categoryId: 2, year: 2026, month: 1, amount: 500 }],
            transactions: [],
            transfers: [],
        }),
    });
});
afterEach(() => window.history.replaceState({}, "", "/"));
const snapshot = () => useStore.getState().snapshot!;
const budget = () => computeRange(snapshot(), 2026, 2026).get(2026)!;

it("excludes tracking openings and applies both directions of demo transfers", async () => {
    expect(budget().available[0]).toBe(4500);
    await useStore.getState().createTransfer({
        fromAccountId: 1,
        toAccountId: 2,
        categoryId: 2,
        amount: 500,
        date: "2026-01-02",
    });
    expect(budget().byCategory.get(2)![0]!.balance).toBe(0);
    expect(budget().available[0]).toBe(4500);
    await useStore.getState().createTransfer({
        fromAccountId: 2,
        toAccountId: 1,
        categoryId: 1,
        amount: 100,
        date: "2026-02-01",
    });
    expect(budget().income[1]).toBe(100);
    expect(budget().available[1]).toBe(4600);
});

it("uses only the incoming budget category for a transfer from tracking", async () => {
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: buildSnapshot({
                transactions: [
                    { id: 1, accountId: 2, amount: -300, categoryId: 2, date: "2026-01-02" },
                    { id: 2, accountId: 1, amount: 300, categoryId: 1, date: "2026-01-02" },
                ],
            }).transactions,
        },
    });
    await expect(useStore.getState().convertToTransfer(1, 1)).rejects.toThrow(/category/);
    await useStore.getState().linkTransfer(1, 2);
    expect(snapshot().transactions.find((t) => t.id === 1)?.categoryId).toBeNull();
    expect(snapshot().transactions.find((t) => t.id === 2)?.categoryId).toBe(1);
    expect(budget().income[0]).toBe(5300);
    expect(budget().available[0]).toBe(4800);
});

it("allows goal deposits but not withdrawals classified as expenses", async () => {
    const body = { fromAccountId: 2, toAccountId: 1, amount: 25, date: "2026-01-02" };
    await expect(useStore.getState().createTransfer({ ...body, categoryId: 2 })).rejects.toThrow(
        /category/,
    );
    await useStore
        .getState()
        .createTransfer({ ...body, fromAccountId: 1, toAccountId: 2, categoryId: 3 });
    expect(snapshot().transactions[0]?.categoryId).toBe(3);
});

it("only locks scope for accounts with history, in both directions", async () => {
    const store = useStore.getState();
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: buildSnapshot({
                transactions: [
                    { id: 1, accountId: 1, amount: 200, date: "2026-01-01", categoryId: 1 },
                ],
            }).transactions,
        },
    });
    await expect(store.patchAccount(1, { offBudget: true })).rejects.toThrow(/participation/);
    await expect(store.deleteAccount(1, 2)).rejects.toThrow(/boundary/);
    await store.patchAccount(2, { offBudget: false });
    expect(snapshot().accounts[1]?.offBudget).toBe(false);
    await store.patchAccount(2, { offBudget: true });
    await store.deleteAccount(2, 1);
    expect(snapshot().accounts.map((a) => a.id)).toEqual([1]);
    await store.patchAccount(1, { type: "cash" });
    expect(snapshot().accounts[0]?.type).toBe("cash");
});

it("renames tracking accounts and reassigns only to another tracking account", async () => {
    const store = useStore.getState();
    const target = await store.createAccount({
        name: "Other vault",
        type: "cash",
        offBudget: true,
    });
    await store.createTransfer({
        fromAccountId: 2,
        toAccountId: 1,
        categoryId: 1,
        amount: 100,
        date: "2026-01-02",
    });
    await store.patchAccount(2, { name: "Original" });
    await store.patchAccount(2, { type: "cash", offBudget: true });
    await store.deleteAccount(2, target);
    expect(snapshot().transactions[0]?.accountId).toBe(target);
    const transactions = snapshot().transactions;
    await expect(store.deleteAccount(target)).rejects.toThrow(/existing transactions/);
    expect(snapshot().accounts.some((a) => a.id === target)).toBe(true);
    expect(snapshot().transactions).toBe(transactions);
});

it.each([
    { offBudget: false, storage: "visible" },
    { offBudget: true, storage: "visible" },
    { offBudget: false, storage: "hidden" },
    { offBudget: true, storage: "hidden" },
    { offBudget: false, storage: "mixed" },
    { offBudget: true, storage: "mixed" },
])(
    "rejects demo account reassignment that would collapse a transfer ($storage, off budget: $offBudget)",
    async ({ offBudget, storage }) => {
        useStore.setState({
            snapshot: {
                ...snapshot(),
                accounts: snapshot().accounts.map((account) => ({ ...account, offBudget })),
            },
        });
        const store = useStore.getState();
        await store.createTransfer({
            fromAccountId: 1,
            toAccountId: 2,
            amount: 100,
            date: "2026-01-02",
        });
        if (storage !== "visible") {
            const transactions = snapshot().transactions.map((t) => ({
                ...t,
                hidden: storage === "hidden" || t.accountId === 1,
            }));
            useStore.setState({
                snapshot: { ...snapshot(), transactions: transactions.filter((t) => !t.hidden) },
                hiddenTx: transactions.filter((t) => t.hidden),
            });
        }
        const before = snapshot();
        const ledger = structuredClone(before);
        const hidden = useStore.getState().hiddenTx;
        const hiddenLedger = structuredClone(hidden);
        await expect(store.deleteAccount(1, 2)).rejects.toThrow(
            "Split transfers between these accounts first",
        );
        expect(snapshot()).toBe(before);
        expect(snapshot()).toEqual(ledger);
        expect(useStore.getState().hiddenTx).toBe(hidden);
        expect(useStore.getState().hiddenTx).toEqual(hiddenLedger);
    },
);

it("converts an incoming budget transaction without borrowing a tracking category", async () => {
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: buildSnapshot({
                transactions: [
                    { id: 1, accountId: 1, amount: 300, categoryId: 1, date: "2026-01-02" },
                    { id: 2, accountId: 2, amount: 300, categoryId: 2, date: "2026-01-04" },
                ],
            }).transactions,
        },
    });
    await useStore.getState().convertToTransfer(1, 2);
    expect(snapshot().transactions.find((t) => t.id === 1)?.categoryId).toBe(1);
    await expect(useStore.getState().convertToTransfer(2, 1)).rejects.toThrow(/category/);
});

it("protects hidden history from scope changes and reassigns it within scope", async () => {
    const store = useStore.getState();
    const hiddenTx = buildSnapshot({
        transactions: [
            { id: 7, accountId: 2, categoryId: 2, amount: -100, hidden: true, transferId: "pair" },
        ],
    }).transactions;
    useStore.setState({ hiddenTx });
    await expect(store.patchAccount(2, { offBudget: false })).rejects.toThrow(/participation/);
    await expect(store.deleteAccount(2, 1)).rejects.toThrow(/boundary/);
    await expect(store.deleteCategory(2)).rejects.toThrow(/merge it first/);
    const target = await store.createAccount({ name: "Other", type: "cash", offBudget: true });
    await store.deleteAccount(2, target);
    expect(useStore.getState().hiddenTx?.[0]?.accountId).toBe(target);
});

it("keeps a transfer category until it is merged", async () => {
    const store = useStore.getState();
    await store.createTransfer({
        fromAccountId: 1,
        toAccountId: 2,
        categoryId: 2,
        amount: 50,
        date: "2026-01-02",
    });
    await expect(store.deleteCategory(2)).rejects.toThrow(/merge it first/);
    expect(snapshot().transactions[0]?.categoryId).toBe(2);
    const target = await store.createCategory({ name: "Replacement", groupId: 2 });
    await store.mergeCategory(2, target);
    expect(snapshot().transactions[0]?.categoryId).toBe(target);
});

it("rejects a demo refund credited outside the budget", async () => {
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: buildSnapshot({
                transactions: [
                    { id: 1, accountId: 1, categoryId: 2, amount: -300, date: "2026-01-01" },
                    { id: 2, accountId: 2, amount: 100, date: "2026-01-02" },
                ],
            }).transactions,
        },
    });
    await expect(useStore.getState().linkRefund(2, 1)).rejects.toThrow();
    expect(snapshot().transactions[1]?.refundOfId).toBeFalsy();
    const store = useStore.getState();
    await store.updateTransaction(2, { accountId: 1 });
    await store.linkRefund(2, 1);
    for (const id of [1, 2]) await store.updateTransaction(id, { accountId: 2 });
    expect(snapshot().transactions.map((t) => t.accountId)).toEqual([1, 1]);
    const refund = snapshot().transactions.find((t) => t.id === 2)!;
    expect(refund.refundOfId).toBe(1);
    useStore.setState({
        hiddenTx: [{ ...refund, hidden: true }],
        snapshot: {
            ...snapshot(),
            transactions: snapshot().transactions.filter((t) => t.id !== 2),
        },
    });
    await store.updateTransaction(1, { accountId: 2 });
    expect(snapshot().transactions[0]?.accountId).toBe(1);
});

it("rejects a missing or wrong category without creating demo rows", async () => {
    const body = { fromAccountId: 1, toAccountId: 2, amount: 500, date: "2026-01-02" };
    await expect(useStore.getState().createTransfer(body)).rejects.toThrow(/category/);
    await expect(useStore.getState().createTransfer({ ...body, categoryId: 1 })).rejects.toThrow(
        /category/,
    );
    expect(snapshot().transactions).toHaveLength(0);
});

it("preserves the budget category when converting and linking demo transactions", async () => {
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: buildSnapshot({
                transactions: [
                    { id: 1, accountId: 1, amount: -300, categoryId: 2, date: "2026-01-02" },
                    { id: 2, accountId: 2, amount: 300, date: "2026-01-02" },
                    { id: 3, accountId: 1, amount: -200, categoryId: 2, date: "2026-01-03" },
                ],
            }).transactions,
        },
    });
    await useStore.getState().linkTransfer(1, 2);
    await useStore.getState().convertToTransfer(3, 2);
    expect(snapshot().transactions.find((t) => t.id === 1)?.categoryId).toBe(2);
    expect(snapshot().transactions.find((t) => t.id === 3)?.categoryId).toBe(2);
    expect(budget().byCategory.get(2)![0]!.balance).toBe(0);
    await expect(useStore.getState().patchAccount(2, { offBudget: false })).rejects.toThrow(
        /participation/,
    );
    await expect(useStore.getState().deleteAccount(2, 1)).rejects.toThrow(/boundary/);
});

it.each([
    [-300, 1],
    [300, 2],
    [300, 3],
])(
    "categorizes the generated budget leg when converting tracking %i with category %i",
    async (amount, categoryId) => {
        useStore.setState({
            snapshot: {
                ...snapshot(),
                transactions: buildSnapshot({
                    transactions: [
                        { id: 1, accountId: 2, amount, categoryId: 2, date: "2026-01-02" },
                    ],
                }).transactions,
            },
        });
        const { transferId } = await useStore.getState().convertToTransfer(1, 1, categoryId);
        expect(snapshot().transactions.find((t) => t.id === 1)).toMatchObject({
            accountId: 2,
            amount,
            categoryId: null,
            transferId,
        });
        expect(snapshot().transactions.find((t) => t.id === 2)).toMatchObject({
            accountId: 1,
            amount: -amount,
            categoryId,
            transferId,
        });
        if (amount < 0) {
            expect(budget().income[0]).toBe(5300);
            expect(budget().available[0]).toBe(4800);
        } else {
            expect(budget().byCategory.get(categoryId)![0]!.balance).toBe(
                categoryId === 2 ? 200 : -300,
            );
            expect(budget().available[0]).toBe(4500);
        }
    },
);
