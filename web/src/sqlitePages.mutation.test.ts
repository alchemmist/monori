import { webcrypto } from "node:crypto";
import { afterEach, expect, it, vi } from "vitest";
import { forgetSqlitePages, sqlitePage, type PageRequest } from "./sqlitePages.js";

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

it("forwards row windows only when requested and clears deadlines on replies and worker errors", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
        "encrypt",
        "decrypt",
    ]);
    vi.useFakeTimers();
    const locks = { request: async (_: string, fn: () => Promise<unknown>) => fn() };
    vi.stubGlobal("navigator", { locks });
    const calls: PageRequest[] = [];
    const terminate = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            onmessage!: (event: { data: undefined }) => void;
            onmessageerror!: () => void;
            terminate = terminate;
            postMessage(request: PageRequest) {
                calls.push(request);
                if (calls.length === 3) this.onmessageerror();
                else this.onmessage({ data: undefined });
            }
        },
    );
    const current = () => true;
    expect(await sqlitePage("page", current, key)).toBeUndefined();
    expect(calls[0]).toMatchObject({ address: "page", update: false, revision: null });
    expect(calls[0]).not.toHaveProperty("window");
    expect(vi.getTimerCount()).toBe(0);
    await sqlitePage("page", current, key, undefined, false, "2", [4, 3]);
    expect(calls[1]).toMatchObject({ window: [4, 3], revision: "2" });
    await expect(sqlitePage("page", current, key)).rejects.toThrow("Ledger storage unavailable");
    expect(vi.getTimerCount()).toBe(0);
    expect(terminate).toHaveBeenCalledOnce();
});

it("skips cleanup when either the lock manager or storage is unavailable", async () => {
    const request = vi.fn();
    vi.stubGlobal("navigator", { locks: { request } });
    await forgetSqlitePages();
    expect(request).not.toHaveBeenCalled();
    vi.stubGlobal("navigator", { storage: {} });
    await expect(forgetSqlitePages()).resolves.toBeUndefined();
});
