import { afterEach, expect, it, vi } from "vitest";
import { buildSnapshot } from "./test/render.js";
import { revisions } from "./engine/ledger.js";
import { readLedgerPage } from "./ledgerTransport.js";

const io = vi.hoisted(() => ({
    request: vi.fn(),
    cache: vi.fn(),
    save: vi.fn(),
    reconstruct: vi.fn(),
    read: vi.fn(),
}));
vi.mock("./apiTransport.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./apiTransport.js")>()),
    apiFetch: io.request,
}));
vi.mock("./ledgerCache.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./ledgerCache.js")>()),
    pageCache: io.cache,
}));
vi.mock("./engine/kernel.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./engine/kernel.js")>()),
    ensureKernelReady: async () => undefined,
}));
vi.mock("./ledgerDelta.js", () => ({ reconstruct: io.reconstruct }));
vi.mock("../mfk/mfk_wasm.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("../mfk/mfk_wasm.js")>()),
    LedgerPage: class {
        constructor(bytes: Uint8Array) {
            io.read(bytes);
        }
        count() {
            return 0;
        }
        total() {
            return 0;
        }
    },
}));
const url = "/api/transactions";
const data = new Uint8Array([5]).buffer;
const media = "application/vnd.monori.ledger";
const delta = "application/vnd.monori.delta";
afterEach(() => {
    vi.resetAllMocks();
    localStorage.removeItem("monori_ledger_storage");
});
it.each([
    ["sqlite", "one", "one", true],
    ["sqlite", "one", "two", false],
    ["sqlite", undefined, "one", false],
    ["memory", "one", "one", false],
] as const)(
    "persists revalidated %s data only for a matching revision (%s, %s)",
    async (storage, expected, revision, persist) => {
        const snapshot = buildSnapshot();
        if (expected !== undefined) revisions.set(snapshot, expected);
        localStorage.setItem("monori_ledger_storage", storage);
        io.cache.mockResolvedValue({ data, save: io.save });
        io.save.mockResolvedValue(undefined);
        io.request.mockResolvedValue(
            new Response(null, { status: 304, headers: { "X-Monori-Ledger": revision } }),
        );
        const page = await readLedgerPage(url, false, snapshot);
        expect(revisions.get(page)).toBe(revision);
        expect(io.read).toHaveBeenCalledWith(new Uint8Array(data));
        expect(io.save).toHaveBeenCalledTimes(persist ? 1 : 0);
    },
);
it("retries a broken delta once without the cached base", async () => {
    io.cache.mockResolvedValue({ data, save: io.save });
    io.reconstruct.mockRejectedValue(new Error("invalid delta"));
    io.request
        .mockResolvedValueOnce(new Response(data, { headers: { "Content-Type": delta } }))
        .mockResolvedValueOnce(
            new Response(new Uint8Array([7]), { headers: { "Content-Type": media } }),
        );
    await readLedgerPage(url);
    expect(io.request).toHaveBeenCalledTimes(2);
    expect(io.cache).toHaveBeenCalledOnce();
    expect(io.reconstruct).toHaveBeenCalledOnce();
    expect(io.read).toHaveBeenCalledExactlyOnceWith(new Uint8Array([7]));
});
it.each([
    [500, true],
    [200, false],
] as const)(
    "does not reconstruct a delta for status %s with cached base %s",
    async (status, base) => {
        io.cache.mockResolvedValue(base ? { data, save: io.save } : undefined);
        io.request.mockResolvedValue(
            new Response("bad response", { status, headers: { "Content-Type": delta } }),
        );
        await expect(readLedgerPage(url)).rejects.toThrow();
        expect(io.reconstruct).not.toHaveBeenCalled();
        expect(io.read).not.toHaveBeenCalled();
    },
);
