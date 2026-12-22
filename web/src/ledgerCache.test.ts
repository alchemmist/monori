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
