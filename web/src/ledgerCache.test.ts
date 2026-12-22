import { webcrypto } from "node:crypto";
import { Blob } from "node:buffer";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { forgetLedger, ledgerCache } from "./ledgerCache.js";

const token = "one";
const url = "/api/transactions?limit=1000&offset=0";
const packet = new Uint8Array([77, 70, 75, 76, 1, 0, 0]);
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
    const patch = new Uint8Array([77, 70, 75, 68, 1, 1, 0]);
    const { pageTag } = await import("./ledgerDelta.js");
    const target = await pageTag(new Uint8Array([77, 70, 75, 76, 1, 1, 0]).buffer);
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
