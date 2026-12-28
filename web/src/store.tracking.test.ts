import { afterEach, beforeEach, expect, it } from "vitest";
import { useStore } from "./store.js";
import { buildSnapshot, tx } from "./test/render.js";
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

it("moves available funds without categorizing transfers in either direction", async () => {
    const store = useStore.getState();
    expect(budget().available[0]).toBe(4500);
    await store.createTransfer({
        fromAccountId: 1,
        toAccountId: 2,
        amount: 500,
        date: "2026-01-02",
    });
    await store.createTransfer({
        fromAccountId: 2,
        toAccountId: 1,
        amount: 100,
        date: "2026-02-01",
    });
    expect(snapshot().transactions.map((t) => t.categoryId)).toEqual([null, null, null, null]);
    const year = budget();
    expect(year.byCategory.get(2)![0]!.balance).toBe(500);
    expect(year.income[1]).toBe(0);
    expect(year.available.slice(0, 2)).toEqual([4000, 4100]);

    const history = snapshot().transactions;
    await store.patchAccount(2, { offBudget: false });
    expect(snapshot().accounts[1]?.offBudget).toBe(false);
    expect(budget().available.slice(0, 2)).toEqual([14500, 14500]);
    await store.patchAccount(2, { offBudget: true });
    expect(snapshot().accounts[1]?.offBudget).toBe(true);
    expect(budget().available.slice(0, 2)).toEqual([4000, 4100]);
    expect(snapshot().transactions).toBe(history);
});

it.each([
    { from: 1, to: 2, outCategory: null, inCategory: null },
    { from: 2, to: 1, outCategory: 2, inCategory: 1 },
])(
    "links demo transfers from account $from to $to without a category",
    async ({ from, to, outCategory, inCategory }) => {
        const store = useStore.getState();
        useStore.setState({
            snapshot: {
                ...snapshot(),
                transactions: [
                    tx(1, { accountId: from, amount: -300, categoryId: outCategory }),
                    tx(2, { accountId: to, amount: 300, categoryId: inCategory }),
                ],
            },
        });
        const id = await store.linkTransfer(1, 2);
        expect(snapshot().transactions.map((t) => t.categoryId)).toEqual([null, null]);
        await store.splitTransfer(id);
        expect(snapshot().transactions.map((t) => t.categoryId)).toEqual([outCategory, inCategory]);
    },
);

it("switches a populated account without losing categorized history", async () => {
    const store = useStore.getState();
    const transactions = [tx(1, { accountId: 1, amount: 200, date: "2026-01-01", categoryId: 1 })];
    useStore.setState({ snapshot: { ...snapshot(), transactions } });
    expect(budget().available[0]).toBe(4700);
    await expect(store.deleteAccount(1, 2)).rejects.toThrow(/boundary/);
    await store.patchAccount(1, { offBudget: true });
    expect(budget().available[0]).toBe(-500);
    await store.patchAccount(1, { offBudget: false });
    expect(budget().available[0]).toBe(4700);
    expect(snapshot().transactions).toEqual(transactions);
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

it.each([
    [1, 2, -300],
    [1, 2, 300],
    [2, 1, -300],
    [2, 1, 300],
])("converts account %i to a transfer with account %i for %i", async (accountId, other, amount) => {
    const original = tx(1, { accountId, amount, categoryId: 2 });
    useStore.setState({ snapshot: { ...snapshot(), transactions: [original] } });
    const store = useStore.getState();
    const { transferId } = await store.convertToTransfer(1, other);
    expect(snapshot().transactions.find((t) => t.id === 1)).toMatchObject({
        accountId,
        amount,
        categoryId: null,
        transferId,
    });
    expect(snapshot().transactions.find((t) => t.id === 2)).toMatchObject({
        accountId: other,
        amount: -amount,
        categoryId: null,
        transferId,
    });
    await store.splitTransfer(transferId);
    expect(snapshot().transactions.find((t) => t.id === 1)).toEqual(original);
    expect(snapshot().transactions.find((t) => t.id === 2)?.categoryId).toBeNull();
});

it("switches an account with hidden history and reassigns it within scope", async () => {
    const store = useStore.getState();
    const hiddenTx = [tx(7, { accountId: 2, amount: -100, hidden: true })];
    useStore.setState({ hiddenTx });
    await expect(store.deleteAccount(2, 1)).rejects.toThrow(/boundary/);
    await store.patchAccount(2, { offBudget: false });
    expect(snapshot().accounts[1]?.offBudget).toBe(false);
    expect(useStore.getState().hiddenTx).toBe(hiddenTx);
    await store.deleteAccount(2, 1);
    expect(useStore.getState().hiddenTx?.[0]?.accountId).toBe(1);
});

it("does not require merging a category used by a legacy demo transfer", async () => {
    useStore.setState({
        snapshot: {
            ...snapshot(),
            transactions: [tx(1, { transferId: "legacy", categoryId: 2 })],
        },
    });
    await useStore.getState().deleteCategory(2);
    expect(snapshot().transactions[0]?.categoryId).toBeNull();
});

it.each([false, true])(
    "blocks switching either side of a cross-account refund (hidden: %s)",
    async (hidden) => {
        const store = useStore.getState();
        await store.patchAccount(2, { offBudget: false });
        const purchase = tx(1, { accountId: 1, amount: -300 });
        const refund = tx(2, { accountId: 2, amount: 100, refundOfId: 1, hidden });
        useStore.setState({
            snapshot: { ...snapshot(), transactions: hidden ? [purchase] : [purchase, refund] },
            hiddenTx: hidden ? [refund] : null,
        });
        const before = snapshot();
        for (const id of [1, 2]) {
            await expect(store.patchAccount(id, { offBudget: true })).rejects.toThrow(/refund/i);
            expect(snapshot()).toBe(before);
        }
    },
);

it("allows account edits that leave an existing cross-scope refund unchanged", async () => {
    const transactions = [
        tx(1, { accountId: 1, amount: -300 }),
        tx(2, { accountId: 2, amount: 100, refundOfId: 1 }),
    ];
    useStore.setState({ snapshot: { ...snapshot(), transactions } });
    const store = useStore.getState();
    await store.patchAccount(1, { name: "Card" });
    await store.patchAccount(2, { name: "Vault", offBudget: true });
    expect(snapshot().accounts[0]?.name).toBe("Card");
    expect(snapshot().accounts[1]).toMatchObject({ name: "Vault", offBudget: true });
    expect(snapshot().transactions).toEqual(transactions);
});

it("does not block a switch because of a refund between two other accounts", async () => {
    const store = useStore.getState();
    await store.patchAccount(2, { offBudget: false });
    const other = await store.createAccount({ name: "Vault" });
    const transactions = [
        tx(1, { accountId: 1, amount: -300 }),
        tx(2, { accountId: 2, amount: 100, refundOfId: 1 }),
    ];
    useStore.setState({ snapshot: { ...snapshot(), transactions } });
    await store.patchAccount(other, { offBudget: true });
    expect(snapshot().accounts.find((a) => a.id === other)?.offBudget).toBe(true);
    expect(snapshot().transactions).toEqual(transactions);
});

it("does not infer a budget boundary from an unloaded purchase", async () => {
    const refund = tx(2, { accountId: 1, amount: 100, refundOfId: 1 });
    useStore.setState({ snapshot: { ...snapshot(), transactions: [refund] } });
    await useStore.getState().patchAccount(1, { offBudget: true });
    expect(snapshot().accounts[0]?.offBudget).toBe(true);
    expect(snapshot().transactions).toEqual([refund]);
});

it.each([
    { id: 1, offBudget: true },
    { id: 2, offBudget: false },
])(
    "allows switching account $id to reunite a hidden purchase with its refund",
    async ({ id, offBudget }) => {
        const purchase = tx(1, { accountId: 1, amount: -300, hidden: true });
        const refund = tx(2, { accountId: 2, amount: 100, refundOfId: 1, hidden: true });
        useStore.setState({ hiddenTx: [purchase, refund] });
        await useStore.getState().patchAccount(id, { offBudget });
        expect(snapshot().accounts.find((a) => a.id === id)?.offBudget).toBe(offBudget);
        expect(useStore.getState().hiddenTx).toEqual([purchase, refund]);
    },
);

it("allows switching both sides of a same-account refund together", async () => {
    const transactions = [
        tx(1, { accountId: 2, amount: -300 }),
        tx(2, { accountId: 2, amount: 100, refundOfId: 1 }),
    ];
    useStore.setState({ snapshot: { ...snapshot(), transactions } });
    await useStore.getState().patchAccount(2, { offBudget: false });
    expect(snapshot().accounts[1]?.offBudget).toBe(false);
    expect(snapshot().transactions).toEqual(transactions);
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

it("keeps purchases on budget when only hidden transactions carry their refund link", async () => {
    const purchase = tx(1, { accountId: 1, amount: -500 });
    const other = tx(2, { accountId: 1, amount: -300 });
    useStore.setState({
        snapshot: { ...snapshot(), transactions: [purchase, other] },
        hiddenTx: [tx(3, { hidden: true }), tx(4, { hidden: true, refundOfId: 1 })],
    });
    const store = useStore.getState();
    await store.updateTransaction(1, { accountId: 2 });
    expect(snapshot().transactions.find((t) => t.id === 1)?.accountId).toBe(1);
    expect(useStore.getState().toast?.title).toBe("Refunds cannot cross the budget boundary");
    await store.updateTransaction(1, { comment: "Kept" });
    expect(snapshot().transactions.find((t) => t.id === 1)?.comment).toBe("Kept");
    await store.updateTransaction(2, { accountId: 2 });
    expect(snapshot().transactions.find((t) => t.id === 2)?.accountId).toBe(2);
});
