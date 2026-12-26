import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useStore } from "./store.js";
import { api } from "./api.js";
import type { TransactionPatch } from "./types.js";
import { buildSnapshot, resetStore, setPath } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/demo");
    useStore.setState({
        snapshot: buildSnapshot({
            baseCurrency: "USD",
            rates: [
                { code: "USD", rate: 80 },
                { code: "EUR", rate: 120 },
            ],
            accounts: [
                { id: 1, currency: "RUB", openingBalance: 0, openingBaseAmount: 0 },
                { id: 2, currency: "EUR", openingBalance: 200, openingBaseAmount: 300 },
                { id: 3, currency: "USD", openingBalance: 100, openingBaseAmount: 100 },
            ],
            categories: [{ id: 1, groupId: 1, goalTarget: 600 }],
            budgets: [{ categoryId: 1, year: 2026, month: 7, amount: 300 }],
            transactions: [],
        }),
    });
});
afterEach(() => {
    resetStore();
    setPath("/");
    vi.restoreAllMocks();
});

it("uses the chosen account's currency and independently values a currency override", async () => {
    const store = useStore.getState();
    const native = await store.addTransaction({ accountId: 2, date: "2026-07-01", amount: 200 });
    expect(native).toMatchObject({
        currency: "EUR",
        amount: 200,
        accountAmount: 200,
        baseAmount: 300,
    });
    const foreign = await store.addTransaction({
        accountId: 1,
        date: "2026-07-01",
        amount: 100,
        currency: "EUR",
    });
    expect(foreign).toMatchObject({
        currency: "EUR",
        amount: 100,
        accountAmount: 12000,
        baseAmount: 150,
    });
    await store.updateTransaction(native.id, { accountId: 3, amount: 400 });
    expect(
        useStore.getState().snapshot!.transactions.find((row) => row.id === native.id),
    ).toMatchObject({ currency: "EUR", amount: 400, accountAmount: 600, baseAmount: 600 });
});

it("reprices only transactions on the changed account and preserves the original currency", async () => {
    const store = useStore.getState();
    const native = await store.addTransaction({ accountId: 2, date: "2026-07-01", amount: 200 });
    const untouched = await store.addTransaction({ accountId: 1, date: "2026-07-01", amount: 100 });
    await store.patchAccount(2, { currency: "USD", openingBalance: 500 });
    expect(useStore.getState().snapshot!.accounts[1]).toMatchObject({
        currency: "USD",
        openingBalance: 500,
        openingBaseAmount: 500,
    });
    expect(
        useStore.getState().snapshot!.transactions.find((row) => row.id === native.id),
    ).toMatchObject({ currency: "EUR", accountAmount: 300 });
    expect(
        useStore.getState().snapshot!.transactions.find((row) => row.id === untouched.id),
    ).toEqual(untouched);
    await store.deleteAccount(2, 3);
    expect(
        useStore.getState().snapshot!.transactions.find((row) => row.id === native.id),
    ).toMatchObject({ currency: "EUR", amount: 200, accountId: 3, accountAmount: 300 });
});

it("converts openings, plans and savings targets from a foreign reporting currency", async () => {
    const store = useStore.getState();
    const id = await store.createAccount({ name: "Euros", currency: "EUR", openingBalance: 400 });
    expect(
        useStore.getState().snapshot!.accounts.find((row) => row.id === id)!.openingBaseAmount,
    ).toBe(600);
    await store.setBaseCurrency("EUR");
    const snapshot = useStore.getState().snapshot!;
    expect(snapshot.accounts.map((row) => row.openingBaseAmount)).toEqual([0, 200, 67, 400]);
    expect(snapshot.budgets[0]!.amount).toBe(200);
    expect(snapshot.categories[0]!.goalTarget).toBe(400);
    await store.setBaseCurrency("RUB");
    expect(useStore.getState().snapshot!.accounts.map((row) => row.openingBaseAmount)).toEqual([
        0, 24000, 8000, 48000,
    ]);
    expect(useStore.getState().snapshot!.budgets[0]!.amount).toBe(24000);
    expect(useStore.getState().snapshot!.categories[0]!.goalTarget).toBe(48000);
});

it("books reconciliation in the account currency and values it in reporting currency", async () => {
    const result = await useStore.getState().reconcileAccount(2, 300);
    expect(result.delta).toBe(100);
    expect(useStore.getState().snapshot!.transactions[0]).toMatchObject({
        currency: "EUR",
        amount: 100,
        accountAmount: 100,
        baseAmount: 150,
    });
});

it("falls back through snapshot, user and default reporting currencies", () => {
    expect(useStore.getState().baseCurrency()).toBe("USD");
    useStore.setState({
        snapshot: null,
        user: { id: 1, email: "u@example.com", baseCurrency: "EUR" },
    });
    expect(useStore.getState().baseCurrency()).toBe("EUR");
    expect(useStore.getState().rates()).toEqual([]);
    useStore.setState({ user: null });
    expect(useStore.getState().baseCurrency()).toBe("RUB");
});

it("reloads server valuations after a manual write", async () => {
    setPath("/transactions");
    vi.spyOn(api, "createTx").mockResolvedValue({ id: 77 });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    await useStore.getState().addTransaction({ accountId: 2, date: "2026-07-01", amount: 100 });
    expect(load).toHaveBeenCalledOnce();
    load.mockClear();
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    await useStore.getState().updateTransaction(77, { amount: 200 });
    expect(load).toHaveBeenCalledOnce();
});

it("reprices a changed opening balance while retaining a foreign account currency", async () => {
    await useStore.getState().patchAccount(2, { openingBalance: 400 });
    expect(useStore.getState().snapshot!.accounts[1]).toMatchObject({
        currency: "EUR",
        openingBalance: 400,
        openingBaseAmount: 600,
    });
});

it("uses the fallback denomination while an account is absent from the local cache", async () => {
    setPath("/transactions");
    const snapshot = useStore.getState().snapshot!;
    useStore.setState({ snapshot: { ...snapshot, accounts: [] } });
    vi.spyOn(api, "createTx").mockResolvedValue({ id: 99 });
    const load = vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    await expect(
        useStore.getState().addTransaction({ accountId: 99, date: "2026-07-01", amount: 80 }),
    ).resolves.toMatchObject({ currency: "RUB", amount: 80, baseAmount: 1, accountAmount: 80 });
    expect(load).toHaveBeenCalledOnce();
});

it.each([
    [{ amount: 200 }, 16000, 200],
    [{ currency: "EUR" }, 16000, 200],
    [{ accountId: 2 }, 8000, 8000],
    [{ date: "2026-06-01" }, 9000, 100],
] satisfies Array<[TransactionPatch, number, number]>)(
    "refreshes server-valued amounts during background loading (%j)",
    async (patch, baseAmount, accountAmount) => {
        setPath("/transactions");
        const initial = buildSnapshot({
            baseCurrency: "RUB",
            rates: [
                { code: "USD", rate: 80 },
                { code: "EUR", rate: 160 },
            ],
            accounts: [
                { id: 1, currency: "USD" },
                { id: 2, currency: "RUB" },
            ],
            transactions: [
                {
                    id: 1,
                    accountId: 1,
                    date: "2026-07-01",
                    amount: 100,
                    currency: "USD",
                    baseAmount: 8000,
                    accountAmount: 100,
                },
            ],
            transactionsTotal: 2,
        });
        useStore.setState({ snapshot: initial, txProgress: { loaded: 1, total: 2 } });
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        vi.spyOn(api, "snapshot").mockResolvedValue(
            buildSnapshot({
                ...initial,
                transactions: [
                    {
                        id: 2,
                        accountId: 1,
                        date: "2026-05-01",
                        amount: 100,
                        currency: "USD",
                        baseAmount: 8000,
                        accountAmount: 100,
                    },
                    {
                        ...initial.transactions[0]!,
                        ...patch,
                        baseAmount,
                        accountAmount,
                    },
                ],
            }),
        );
        await useStore.getState().updateTransaction(1, patch);
        expect(
            useStore.getState().snapshot!.transactions.find((row) => row.id === 1),
        ).toMatchObject({
            ...patch,
            baseAmount,
            accountAmount,
        });
        expect(useStore.getState().txProgress).toBeNull();
    },
);

it("reloads server membership for a metadata edit when no fill is active", async () => {
    setPath("/transactions");
    const snapshot = buildSnapshot({ transactions: [{ id: 1, date: "2026-07-01", amount: 100 }] });
    useStore.setState({ snapshot, txProgress: null });
    vi.spyOn(api, "patchTx").mockResolvedValue({});
    vi.spyOn(api, "snapshot").mockResolvedValue({
        ...snapshot,
        transactions: [],
        transactionsTotal: 0,
    });
    await useStore.getState().updateTransaction(1, { hidden: true });
    expect(useStore.getState().snapshot!.transactions).toEqual([]);
});

it("canonicalizes a hand-typed currency on both entry and edit", async () => {
    const store = useStore.getState();
    const row = await store.addTransaction({
        accountId: 1,
        date: "2026-07-01",
        amount: 100,
        currency: " usd ",
    });
    expect(row).toMatchObject({
        currency: "USD",
        accountAmount: 8000,
        baseAmount: 100,
    });
    await store.updateTransaction(row.id, { currency: "eur" });
    expect(useStore.getState().snapshot!.transactions.find((t) => t.id === row.id)).toMatchObject({
        currency: "EUR",
        accountAmount: 12000,
        baseAmount: 150,
    });
});

it("values a converted transfer's opposite leg in its receiving account currency", async () => {
    const store = useStore.getState();
    const row = await store.addTransaction({
        accountId: 1,
        currency: "EUR",
        amount: -100,
        date: "2026-07-01",
    });
    await store.convertToTransfer(row.id, 3);
    expect(useStore.getState().snapshot!.transactions[1]).toMatchObject({
        accountId: 3,
        amount: 150,
        currency: "USD",
        accountAmount: 150,
        baseAmount: 150,
    });
});

it("does not create a zero-valued opposite transfer leg", async () => {
    const store = useStore.getState();
    const row = await store.addTransaction({ accountId: 1, amount: -1, date: "2026-07-01" });
    await expect(store.convertToTransfer(row.id, 3)).rejects.toThrow("rounds to zero");
    expect(useStore.getState().snapshot!.transactions).toEqual([row]);
});

it("reprices hidden rows before they can return to the visible ledger", async () => {
    const store = useStore.getState();
    const row = await store.addTransaction({ accountId: 2, amount: 200, date: "2026-07-01" });
    store.hideTx(row.id);
    await store.patchAccount(2, { currency: "USD" });
    await store.setBaseCurrency("RUB");
    store.unhideTx(row.id);
    expect(useStore.getState().snapshot!.transactions[0]).toMatchObject({
        currency: "EUR",
        amount: 200,
        accountAmount: 300,
        baseAmount: 24000,
    });
});

it("keeps the original denomination when moving a legacy row without its own currency", async () => {
    const snapshot = useStore.getState().snapshot!;
    useStore.setState({
        snapshot: buildSnapshot({
            ...snapshot,
            transactions: [{ id: 1, accountId: 2, amount: 200 }],
        }),
    });
    await useStore.getState().updateTransaction(1, { accountId: 3 });
    expect(useStore.getState().snapshot!.transactions[0]).toMatchObject({
        currency: "EUR",
        amount: 200,
        accountAmount: 300,
        baseAmount: 300,
    });
});
