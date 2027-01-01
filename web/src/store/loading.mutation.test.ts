import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { cursors } from "../live.js";
import { refreshLive, useStore } from "../store.js";
import { budgetFixture } from "../test/budgetView.js";
import { buildSnapshot, resetStore, setPath, tx } from "../test/render.js";
import type { Snapshot } from "../types.js";

const state = useStore.getState;
const warming = { budgetFloor: 2020, prefetch: true };
const partial = () => buildSnapshot({ transactions: [tx(2)], transactionsTotal: 2 });
const view = () => ({ ...budgetFixture(), transactionsTotal: 2 });

beforeEach(() => {
    resetStore();
    setPath("/budget");
    localStorage.setItem("monori_token", "owner");
});
afterEach(() => {
    localStorage.clear();
    setPath("/");
    vi.restoreAllMocks();
});

it("waits for pending budget changes before requesting a ledger", async () => {
    useStore.setState({ snapshot: view() });
    let confirm!: () => void;
    vi.spyOn(api, "putBudget").mockReturnValue(
        new Promise((resolve) => {
            confirm = () => resolve({});
        }),
    );
    const latest = buildSnapshot({
        budgets: [{ categoryId: 2, year: 2026, month: 1, amount: 1250 }],
    });
    const read = vi.spyOn(api, "snapshot").mockResolvedValue(latest);
    const write = state().setBudget(2, 2026, 1, 1250);
    const opening = state().load();
    await Promise.resolve();
    expect(read).not.toHaveBeenCalled();
    expect(state().snapshot?.budgets).toEqual(latest.budgets);
    confirm();
    await write;
    await expect(opening).resolves.toBeNull();
    expect(state().snapshot).toBe(latest);
});

it.each(["cursor", "total", "owner"])(
    "does not reuse warmed rows after a %s change",
    async (reason) => {
        const budget = view();
        const first = partial();
        cursors.set(budget, "42");
        cursors.set(first, reason === "cursor" ? "41" : "42");
        if (reason === "total") first.transactionsTotal = 1;
        let deliver!: (snapshot: Snapshot) => void;
        const latest = buildSnapshot({ transactions: [tx(5)] });
        const read = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(budget)
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    deliver = resolve;
                }),
            )
            .mockResolvedValue(latest);
        const pages = vi.spyOn(api, "transactions").mockResolvedValue({ rows: [tx(1)], total: 2 });
        await state().load(warming);
        expect(state().cursor).toBe("42");
        const opening = state().load({ ledgerEntry: true });
        if (reason === "owner") useStore.setState({ snapshot: view() });
        deliver(first);
        await expect(opening).resolves.toBeNull();
        expect(read).toHaveBeenCalledTimes(3);
        expect(read).toHaveBeenLastCalledWith({ light: true, limit: 100 });
        expect(pages).not.toHaveBeenCalled();
        expect(state().snapshot).toBe(latest);
        expect(state().cursor).toBeNull();
    },
);

it("does not fall back to another account's ledger after a failed warm read", async () => {
    let fail!: (error: Error) => void;
    const read = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(view())
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                fail = reject;
            }),
        )
        .mockResolvedValue(buildSnapshot());
    await state().load(warming);
    const opening = state().load();
    localStorage.setItem("monori_token", "other");
    fail(new Error("offline"));
    await expect(opening).resolves.toContain("Session changed");
    expect(read).toHaveBeenCalledTimes(2);
    expect(state().loading).toBe(false);
    expect(state().error).toContain("Session changed");
});

it("publishes a light ledger first and starts the older pages exactly once", async () => {
    const first = partial();
    const read = vi.spyOn(api, "snapshot").mockResolvedValue(first);
    const page = vi.spyOn(api, "transactions").mockResolvedValue({ total: 2, rows: [tx(1)] });
    await state().load({ ledgerEntry: true });
    expect(read).toHaveBeenCalledWith({ light: true, limit: 100 });
    expect(state().snapshot).toBe(first);
    expect(state().txProgress).toMatchObject({ loaded: 1, total: 2 });
    expect(page).not.toHaveBeenCalled();
    const start = state().txProgress!.start!;
    start();
    start();
    await vi.waitFor(() => expect(state().txProgress).toBeNull());
    expect(page).toHaveBeenCalledOnce();
    expect(state().snapshot?.transactions).toEqual([tx(1), tx(2)]);
});

it("ignores a staged start after the session changes", async () => {
    vi.spyOn(api, "snapshot").mockResolvedValue(partial());
    const page = vi.spyOn(api, "transactions").mockResolvedValue({ rows: [tx(1)], total: 2 });
    await state().load({ ledgerEntry: true });
    localStorage.setItem("monori_token", "other");
    state().txProgress!.start!();
    expect(page).not.toHaveBeenCalled();
    expect(state().snapshot?.transactions).toEqual([tx(2)]);
});

it("never offers a second stage for a complete or uncounted ledger", async () => {
    vi.spyOn(api, "snapshot")
        .mockResolvedValueOnce(buildSnapshot({ transactions: [tx(1)], transactionsTotal: 1 }))
        .mockResolvedValue(buildSnapshot({ transactions: [tx(2)] }));
    for (const id of [1, 2]) {
        await state().load({ ledgerEntry: true });
        expect(state().txProgress).toBeNull();
        expect(state().snapshot?.transactions).toEqual([tx(id)]);
    }
});

it("keeps the newer budget warm when a superseded request fails", async () => {
    let fail!: (error: Error) => void;
    const first = buildSnapshot({ transactions: [tx(3)], transactionsTotal: 1 });
    const read = vi
        .spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((_, reject) => {
                fail = reject;
            }),
        )
        .mockResolvedValueOnce(budgetFixture())
        .mockResolvedValueOnce(first)
        .mockRejectedValue(new Error("unexpected read"));
    const older = state().load();
    await state().load(warming);
    fail(new Error("offline"));
    await expect(older).resolves.toContain("offline");
    await expect(state().load()).resolves.toBeNull();
    expect(read).toHaveBeenCalledTimes(3);
    expect(state().snapshot).toBe(first);
    expect(state().error).toBeNull();
});

it.each(["refresh", "auth", "reset", "token"])(
    "stops speculative paging after %s invalidation",
    async (reason) => {
        let deliver!: (snapshot: Snapshot) => void;
        vi.spyOn(api, "snapshot")
            .mockResolvedValueOnce(view())
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    deliver = resolve;
                }),
            )
            .mockResolvedValue(budgetFixture());
        const page = vi.spyOn(api, "transactions").mockResolvedValue({ rows: [tx(1)], total: 2 });
        await state().load(warming);
        if (reason === "refresh") await expect(refreshLive(() => true)).resolves.toBe(true);
        if (reason === "auth") {
            vi.spyOn(api, "authMe").mockResolvedValue({ id: 1, email: "test@example.org" });
            await state().checkAuth();
        }
        if (reason === "reset") resetStore();
        if (reason === "token") localStorage.setItem("monori_token", "other");
        deliver(partial());
        await Promise.resolve();
        await Promise.resolve();
        expect(page).not.toHaveBeenCalled();
        expect(state().txProgress).toBeNull();
    },
);

it("refreshes the cursor when supplied and preserves it when omitted", async () => {
    useStore.setState({ snapshot: view(), loading: false, cursor: "previous" });
    const latest = view();
    cursors.set(latest, "latest");
    vi.spyOn(api, "snapshot").mockResolvedValueOnce(latest).mockResolvedValue(view());
    for (let i = 0; i < 2; i++) {
        await expect(refreshLive(() => true)).resolves.toBe(true);
        expect(state().cursor).toBe("latest");
    }
});
