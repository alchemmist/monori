import { revisions } from "./engine/ledger.js";
import { buildSnapshot } from "./test/render.js";
import { openRecords, sealRecords } from "./sqliteRecords.js";
import { webcrypto } from "node:crypto";
import { Blob } from "node:buffer";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { pageCache, localWindow, forgetLedger, ledgerCache } from "./ledgerCache.js";

const token = "one";
const url = "/api/transactions?limit=1000&offset=0";
const packet = new Uint8Array([77, 70, 75, 76, 2, 0, 0]);
function install() {
    localStorage.setItem("monori_token", token);
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("Blob", Blob);
    let stored: Response | undefined;
    const put = vi.fn((_key: string, value: Response) => {
        stored = value;
    });
    const cache = { put, match: () => stored?.clone() };
    vi.stubGlobal("caches", {
        open: async () => cache,
        delete: async () => {
            stored = undefined;
        },
    });
    return cache;
}
afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
});
it("only reuses encrypted bytes after an authenticated not-modified response", async () => {
    const cache = install();
    const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockResolvedValueOnce(
            new Response(packet, { headers: { "Content-Type": "application/vnd.monori.ledger" } }),
        )
        .mockResolvedValueOnce(new Response(null, { status: 304 }))
        .mockResolvedValueOnce(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", fetch);
    expect((await api.transactions()).rows).toEqual([]);
    await vi.waitFor(() => expect(cache.put).toHaveBeenCalledOnce());
    expect((await cache.match()?.arrayBuffer())?.byteLength).toBe(packet.length + 28);
    expect((await api.transactions()).rows).toEqual([]);
    expect(new Headers(fetch.mock.calls[1]?.[1]?.headers).get("If-None-Match")).toMatch(
        /^W\/"[0-9a-f]{64}"$/,
    );
    await expect(api.transactions()).rejects.toThrow("403");
    expect((await ledgerCache(url, "other"))?.data).toBeUndefined();
    expect((await ledgerCache(url + "1", token))?.data).toBeUndefined();
    const old = await ledgerCache(url, token);
    forgetLedger();
    await old?.save(packet.buffer);
    expect(cache.match()).toBeUndefined();
});
it("uses ordinary network reads if cache storage is unavailable", async () => {
    vi.stubGlobal("caches", {
        open: async () => {
            throw new Error("denied");
        },
    });
    expect(await ledgerCache(url, token)).toBeUndefined();
});

it("runs the actual WASM delta worker and retries a bad target once as a full read", async () => {
    const cache = install();
    const cached = await ledgerCache(url, token);
    await cached?.save(packet.buffer);
    const patch = new Uint8Array([77, 70, 75, 68, 2, 1, 0]);
    const { pageTag } = await import("./ledgerDelta.js");
    const target = await pageTag(new Uint8Array([77, 70, 75, 76, 2, 1, 0]).buffer);
    expect((await ledgerCache(url, token))?.etag).toBeDefined();
    const reply = (tag: string) =>
        new Response(patch, {
            headers: { "Content-Type": "application/vnd.monori.delta", "X-Monori-Target": tag },
        });
    const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockResolvedValueOnce(reply(target))
        .mockResolvedValueOnce(reply("bad"))
        .mockResolvedValueOnce(
            new Response(packet, { headers: { "Content-Type": "application/vnd.monori.ledger" } }),
        );
    vi.stubGlobal("fetch", fetch);
    const scope: {
        location: Location;
        onmessage: (event: MessageEvent) => void;
        postMessage: (data: unknown) => void;
    } = { location, onmessage: vi.fn(), postMessage: vi.fn() };
    vi.stubGlobal("self", scope);
    await import("./ledger.worker.js");
    const terminate = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage: (event: MessageEvent) => void = vi.fn();
            terminate = terminate;
            postMessage(data: unknown) {
                scope.postMessage = (result) =>
                    this.onmessage(new MessageEvent("message", { data: result }));
                scope.onmessage(new MessageEvent("message", { data }));
            }
        },
    );
    expect((await api.transactions()).total).toBe(1);
    await vi.waitFor(() => expect(cache.put).toHaveBeenCalledTimes(2));
    expect((await api.transactions()).total).toBe(0);
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(terminate).toHaveBeenCalledTimes(2);
    expect(new Headers(fetch.mock.calls[2]?.[1]?.headers).has("If-None-Match")).toBe(false);
});

it("stores only encrypted pages in SQLite and invalidates queued writes on logout", async () => {
    const cache = install();
    const removeEntry = vi.fn();
    let tail: Promise<unknown> = Promise.resolve();
    vi.stubGlobal("navigator", {
        locks: {
            request: (_: string, fn: () => Promise<unknown>) => {
                tail = tail.then(fn, fn);
                return tail;
            },
        },
        storage: { getDirectory: async () => ({ removeEntry }) },
    });
    localStorage.setItem("monori_ledger_storage", "sqlite");
    let payload: Awaited<ReturnType<typeof sealRecords>> | undefined;
    let fail = false;
    const terminate = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage!: (e: { data: unknown }) => void;
            terminate = terminate;
            async postMessage({ bytes, key, revision }: import("./sqlitePages.js").PageRequest) {
                if (bytes) payload = await sealRecords(key, bytes, undefined, revision);
                const data = payload
                    ? await openRecords(key, payload.manifest, payload.changed)
                    : undefined;
                this.onmessage({ data: fail ? null : data });
            }
        },
    );
    const owner = {};
    await pageCache(url, token, "1", owner, url + "1");
    await pageCache(url + "1", token, "1", owner);
    const page = await ledgerCache(url, token);
    await page?.save(packet.buffer, "0");
    expect((await ledgerCache(url, token, "0"))?.verified).toBe("0");
    expect((await ledgerCache(url, token, "1"))?.verified).toBeUndefined();
    const snapshot = buildSnapshot({ transactionsTotal: 2000 });
    revisions.set(snapshot, "0");
    const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockResolvedValueOnce(
            new Response(null, { status: 304, headers: { "X-Monori-Ledger": "1" } }),
        );
    vi.stubGlobal("fetch", fetch);
    expect((await api.transactions({ snapshot })).total).toBe(0);
    expect(fetch).not.toHaveBeenCalled();
    revisions.set(snapshot, "1");
    expect((await api.transactions({ snapshot })).total).toBe(0);
    expect(fetch).toHaveBeenCalledOnce();
    await vi.waitFor(async () => expect((await ledgerCache(url, token, "1"))?.verified).toBe("1"));
    expect(cache.put).not.toHaveBeenCalled();
    expect(payload?.changed.get(0)?.length).toBe(packet.length + 28);
    expect((await ledgerCache(url, token))?.data).toEqual(packet.buffer);
    localStorage.setItem("monori_token", "other");
    expect((await ledgerCache(url, "other"))?.data).toBeUndefined();
    localStorage.setItem("monori_token", token);
    expect(await localWindow(token, "1", url, [1])).toEqual(packet.buffer);
    fail = true;
    expect(await ledgerCache(url, token)).toBeUndefined();
    expect(terminate).toHaveBeenCalledOnce();
    forgetLedger();
    await vi.waitFor(() =>
        expect(removeEntry).toHaveBeenCalledWith("monori-encrypted-ledger-v1", { recursive: true }),
    );
});

it("skips stale queued requests and terminates failed storage workers", async () => {
    const { sqlitePage } = await import("./sqlitePages.js");
    vi.stubGlobal("navigator", {
        locks: { request: async (_: string, fn: () => Promise<unknown>) => fn() },
    });
    const terminate = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onerror!: () => void;
            terminate = terminate;
            postMessage() {
                this.onerror();
            }
        },
    );
    vi.stubGlobal("crypto", webcrypto);
    const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
        "encrypt",
        "decrypt",
    ]);
    expect(await sqlitePage("page", () => false, key)).toBeUndefined();
    await expect(sqlitePage("page", () => true, key)).rejects.toThrow("unavailable");
    expect(terminate).toHaveBeenCalledOnce();
});

it("authenticates record identity and only rewrites changed slots", async () => {
    install();
    const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
        "encrypt",
        "decrypt",
    ]);
    const original = Uint8Array.from(
        atob(
            "TUZLTAJkAgQKMjAyNi0wMi0wMWQBZAFkBtCn0LDQuQAABm1hbnVhbAAAAQoCAAECAQNhYmMAA1JVQgQxMjM0ARNodHRwczovL2V4YW1wbGUub3JnAAACCjIwMjYtMDItMDH1AQH1AQH1AQbQp9Cw0LkAAAZtYW51YWwAAAACAAAAAQQAAAABBgEDYWJjCvUBAAEBMmQ=",
        ),
        (c) => c.charCodeAt(0),
    );
    const { manifest, changed } = await sealRecords(key, original);
    expect(changed.size).toBe(3);
    expect(await openRecords(key, manifest, changed)).toEqual({
        data: original.buffer,
        revision: null,
    });
    const altered = original.slice();
    altered[altered.length - 1] = 102;
    const edit = await sealRecords(key, altered, manifest);
    expect([...edit.changed.keys()]).toEqual([2]);
    expect(await openRecords(key, edit.manifest, changed)).toBeUndefined();
    expect(await openRecords(key, edit.manifest, new Map([...changed, ...edit.changed]))).toEqual({
        data: altered.buffer,
        revision: null,
    });
    const swapped = new Map(changed);
    swapped.set(1, changed.get(2)!);
    expect(await openRecords(key, manifest, swapped)).toBeUndefined();
    swapped.delete(1);
    expect(await openRecords(key, manifest, swapped)).toBeUndefined();
    const empty = await sealRecords(key, packet, manifest);
    expect(empty.removed).toEqual([1, 2]);
    expect(await openRecords(key, empty.manifest, empty.changed)).toEqual({
        data: packet.buffer,
        revision: null,
    });
    await expect(sealRecords(key, packet, undefined, "9223372036854775808")).rejects.toThrow(
        "Invalid ledger revision",
    );
    const duplicate = original.slice();
    duplicate[7] = 2;
    await expect(sealRecords(key, duplicate)).rejects.toThrow("Duplicate");
});

it("replaces corrupt and evicted cache entries with unconditional authenticated reads", async () => {
    const cache = install();
    const fetch = vi.fn<typeof globalThis.fetch>().mockImplementation(
        async () =>
            new Response(packet, {
                headers: { "Content-Type": "application/vnd.monori.ledger" },
            }),
    );
    vi.stubGlobal("fetch", fetch);
    cache.put(url, new Response(new Uint8Array(32)));
    expect((await api.transactions()).total).toBe(0);
    await vi.waitFor(() => expect(cache.put).toHaveBeenCalledTimes(2));
    await caches.delete("monori-ledger-v1");
    expect((await api.transactions()).total).toBe(0);
    await vi.waitFor(() => expect(cache.put).toHaveBeenCalledTimes(3));
    expect(fetch).toHaveBeenCalledTimes(2);
    for (const [, init] of fetch.mock.calls)
        expect(new Headers(init?.headers).has("If-None-Match")).toBe(false);
});
