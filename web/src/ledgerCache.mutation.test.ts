import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { revisions } from "./engine/ledger.js";
import { forgetLedger, ledgerCache, localWindow, pageCache } from "./ledgerCache.js";
import { sqlitePage } from "./sqlitePages.js";

vi.mock("./sqlitePages.js", () => ({
    sqlitePage: vi.fn(),
    forgetSqlitePages: async () => undefined,
}));
const read = vi.mocked(sqlitePage);
const first = "/api/transactions?limit=2&offset=2";
const next = "/api/transactions?limit=2&offset=4";
const address = (url: string) => `/__monori_cache__/ledger${url}`;
const token = "personal";
const packet = Uint8Array.of(77, 70, 75, 76, 1, 6, 0).buffer;
beforeEach(() => {
    vi.stubGlobal("crypto", webcrypto);
    localStorage.setItem("monori_token", token);
    localStorage.setItem("monori_ledger_storage", "sqlite");
    read.mockReset().mockResolvedValue({ data: packet, revision: "7" });
});
afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
});

it("does not open durable storage for anonymous, empty or demo credentials", async () => {
    localStorage.removeItem("monori_ledger_storage");
    const open = vi.fn().mockRejectedValue(new Error("unavailable"));
    vi.stubGlobal("caches", { open });
    for (const session of [null, "", "demo.test"])
        expect(await ledgerCache(first, session)).toBeUndefined();
    expect(open).not.toHaveBeenCalled();
    expect(await ledgerCache(first, token)).toBeUndefined();
    expect(open).toHaveBeenCalledOnce();
});

it("copies page bytes and only performs incremental saves over unverified existing records", async () => {
    for (const state of ["miss", "stale", "verified"]) {
        read.mockClear();
        if (state === "miss") read.mockResolvedValueOnce(undefined);
        const page = await ledgerCache(first, token, state === "verified" ? "7" : "8");
        const bytes = new Uint8Array([5, 6]);
        await page?.save(bytes.buffer, "9");
        bytes.fill(0);
        const [, current, key, saved, update, revision] = read.mock.calls[1]!;
        expect(key.extractable).toBe(false);
        expect(saved).toEqual(new Uint8Array([5, 6]));
        expect(update).toBe(state === "stale");
        expect(revision).toBe("9");
        expect(current()).toBe(true);
        localStorage.setItem("monori_token", "new");
        expect(current()).toBe(false);
        localStorage.setItem("monori_token", token);
    }
});

it("honors local window misses and ignores rows arriving after a session change", async () => {
    read.mockResolvedValueOnce(undefined);
    expect(await localWindow(token, "7", first, [9])).toBeUndefined();
    expect(read.mock.calls[0]?.slice(3)).toEqual([undefined, false, "7", [9]]);
    read.mockImplementationOnce(async () => {
        localStorage.setItem("monori_token", "other");
        return { revision: "7", data: packet };
    });
    expect(await localWindow(token, "7", first, "table")).toBeUndefined();
});

it("prefetches the next offset once and hydrates both verified pages without a server read", async () => {
    const snapshot = {
        accounts: [],
        categories: [],
        groups: [],
        transactions: [],
        transfers: [],
        budgets: [],
        transactionsTotal: 6,
    };
    revisions.set(snapshot, "7");
    const network = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", network);
    expect((await api.transactions({ snapshot, offset: 2, limit: 2 })).total).toBe(6);
    await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(read.mock.calls.map(([url]) => url).sort()).toEqual([address(first), address(next)]);
    expect((await api.transactions({ snapshot, offset: 4, limit: 2 })).total).toBe(6);
    expect(read).toHaveBeenCalledTimes(2);
    expect(network).not.toHaveBeenCalled();
});

it("consumes a queued page at most once even when the caller rereads an offset", async () => {
    const owner = {};
    await pageCache(first, token, "7", owner, next);
    await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    const hit = await pageCache(next, token, "7", owner);
    expect(hit?.verified).toBe("7");
    expect(read).toHaveBeenCalledTimes(2);
    read.mockResolvedValueOnce(undefined);
    expect((await pageCache(next, token, "7", owner))?.data).toBeUndefined();
    expect(read).toHaveBeenCalledTimes(3);
});

it.each(["owner", "url", "token", "revision", "logout"])(
    "does not reuse a completed prefetch after a change of %s",
    async (change) => {
        const owner = {};
        await pageCache(first, token, "7", owner, next);
        await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
        read.mockResolvedValueOnce(undefined);
        if (change === "logout") forgetLedger();
        const active = change === "token" ? "other" : token;
        localStorage.setItem("monori_token", active);
        const page = await pageCache(
            change === "url" ? first : next,
            active,
            change === "revision" ? "8" : "7",
            change === "owner" ? {} : owner,
        );
        expect(page?.data).toBeUndefined();
        expect(read).toHaveBeenCalledTimes(3);
    },
);

it("does not speculate without a revision, an owner or SQLite storage", async () => {
    const owner = {};
    await pageCache(first, token, undefined, owner, next);
    await pageCache(first, token, "7", undefined, next);
    expect(read).toHaveBeenCalledTimes(2);
    localStorage.removeItem("monori_ledger_storage");
    const open = vi.fn().mockResolvedValue({ match: async () => undefined });
    vi.stubGlobal("caches", { open });
    await pageCache(first, token, "7", owner, next);
    expect(open).toHaveBeenCalledOnce();
});
