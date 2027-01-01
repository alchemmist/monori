import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { beginLoad, endLoad, traceRead } from "../loadTrace.js";
import { refreshLive, useStore } from "../store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "../test/render.js";

const state = useStore.getState;

beforeEach(() => {
    resetStore();
    setPath("/budget");
});
afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    endLoad();
    localStorage.clear();
    setPath("/");
});

it("starts in an unchecked loading state and refuses demo transfers without a ledger", async () => {
    expect(state()).toMatchObject({ loading: true, authChecked: false, snapshot: null });
    setPath("/demo");
    await expect(state().convertToTransfer(3, 2)).rejects.toThrow("store snapshot is not loaded");
});

it("keeps stable split ids and visited state without marking untouched collapsed tabs", () => {
    expect(state().openSplitTabs([3, 5, 7])).toBe(true);
    expect(state().tabs.map((tab) => tab.id)).toEqual([1, 2, 3]);
    expect(state().openSplitTabs([5, 3, 7])).toBe(true);
    expect(state().openSplitTabs([5, 3, 7, 9])).toBe(true);
    expect(state().tabs.map(({ id, props }) => ({ id, ...props }))).toEqual([
        { id: 2, transactionId: 5, visited: true, collapsed: false },
        { id: 1, transactionId: 3, visited: true, collapsed: true },
        { id: 3, transactionId: 7, collapsed: true },
        { id: 4, transactionId: 9, collapsed: true },
    ]);
});

it("discards private tabs without probing an empty session token", async () => {
    localStorage.setItem("monori_token", "");
    state().openTab("note");
    const auth = vi.spyOn(api, "authMe").mockRejectedValue(new Error("unavailable"));
    await state().checkAuth();
    expect(auth).not.toHaveBeenCalled();
    expect(state()).toMatchObject({ tabs: [], authChecked: true, authError: null });
});

it.each([new Error("offline"), { cause: 401 }])(
    "preserves a session when verification fails without a genuine 401 error (%s)",
    async (reason) => {
        localStorage.setItem("monori_token", "saved");
        state().openTab("note");
        vi.spyOn(api, "authMe").mockRejectedValue(reason);
        await state().checkAuth();
        expect(localStorage.getItem("monori_token")).toBe("saved");
        expect(state().tabs).toHaveLength(1);
        expect(state().authError).toContain("Cannot verify");
    },
);

it.each(["401", "login"])(
    "forgets failed writes after %s even if the same token returns",
    async (reason) => {
        localStorage.setItem("monori_token", "same");
        seed();
        vi.spyOn(api, "putBudget").mockRejectedValue(new Error("old error"));
        vi.spyOn(api, "copyBudgetYear").mockResolvedValue({ copied: 0, budgets: [] });
        await expect(state().setBudget(2, 2026, 1, 200)).rejects.toThrow("old error");
        if (reason === "401") {
            vi.spyOn(api, "authMe").mockRejectedValue(new Error("expired", { cause: 401 }));
            await state().checkAuth();
            expect(localStorage.getItem("monori_token")).toBeNull();
            localStorage.setItem("monori_token", "same");
        } else {
            vi.spyOn(api, "authLogin").mockResolvedValue({ access_token: "same" });
            vi.spyOn(api, "authMe").mockResolvedValue({ id: 1, email: "a@b.c" });
            await state().login("a@b.c", "pw");
        }
        await expect(state().copyBudgetYear(2026, 2027)).resolves.toBe(0);
    },
);

it("ends the startup trace, drops persisted pages and ignores in-flight pages on logout", async () => {
    vi.useFakeTimers({ toFake: ["performance"] });
    localStorage.setItem("monori_token", "owner");
    const remove = vi.fn().mockResolvedValue(true);
    vi.stubGlobal("caches", { delete: remove });
    beginLoad(new Response(null, { headers: { "X-Monori-Parent": "parent" } }), "owner");
    const headers = () => {
        const result = { Authorization: "Bearer owner" };
        traceRead("/api/snapshot", result);
        return result;
    };
    expect(headers()).toHaveProperty("traceparent", "parent");
    useStore.setState({ snapshot: buildSnapshot({ transactionsTotal: 1 }) });
    vi.spyOn(api, "transactions").mockResolvedValue({ total: 1, rows: [tx(1)] });
    const pending = state().fillTransactions();
    state().logout();
    localStorage.setItem("monori_token", "owner");
    seed({ transactions: [tx(8)] });
    await pending;
    expect(state().snapshot?.transactions).toEqual([tx(8)]);
    expect(remove).toHaveBeenCalledWith("monori-ledger-v1");
    expect(headers()).not.toHaveProperty("traceparent");
});

it("unblocks live refresh after resetting an unfinished load", async () => {
    let release!: () => void;
    const latest = buildSnapshot({ transactions: [tx(9)] });
    vi.spyOn(api, "snapshot")
        .mockReturnValueOnce(
            new Promise((resolve) => {
                release = () => resolve(buildSnapshot());
            }),
        )
        .mockResolvedValue(latest);
    const pending = state().load();
    resetStore();
    seed();
    await expect(refreshLive(() => true)).resolves.toBe(true);
    release();
    await pending;
    expect(state().snapshot).toBe(latest);
});
