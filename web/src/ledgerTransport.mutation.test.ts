import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Ledger } from "../mfk/mfk_wasm.js";
import { api } from "./api.js";
import { packets, revisions } from "./engine/ledger.js";
import { addReportPage, PendingReport, reportBasis, stopReports } from "./engine/reportWorker.js";
import { pageCache } from "./ledgerCache.js";
import { readLedgerPage, snapshotMedia } from "./ledgerTransport.js";
import { cursors } from "./live.js";
import { durations } from "./loadTrace.js";

vi.mock("./ledgerCache.js", () => ({ pageCache: vi.fn() }));
const cache = vi.mocked(pageCache);
const request = vi.fn<typeof fetch>();
const url = "/api/transactions?limit=3&offset=2";
const save = vi.fn().mockResolvedValue(undefined);
const packet = Uint8Array.of(77, 70, 75, 76, 1, 0, 0);
const media = "application/vnd.monori.ledger";
const metadata = {
    accounts: [],
    categories: [],
    groups: [],
    connections: [],
    budgets: [],
    transactionsTotal: 100,
};
function frame(magic: string, body: object, bytes: Uint8Array) {
    const text = new TextEncoder().encode(JSON.stringify(body));
    const data = new Uint8Array(8 + text.length + bytes.length);
    data.set(new TextEncoder().encode(magic));
    new DataView(data.buffer).setUint32(4, text.length, true);
    data.set(text, 8);
    data.set(bytes, 8 + text.length);
    return data;
}

beforeEach(() => {
    vi.stubGlobal("fetch", request.mockReset());
    cache.mockReset().mockResolvedValue(undefined);
    save.mockClear();
});
afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    durations.fetch = 0;
});

it("measures elapsed view time from a nonzero start and does not invent a live cursor", async () => {
    vi.useFakeTimers();
    vi.advanceTimersByTime(35);
    const view = frame(
        "MBV1",
        { ...metadata, start: 2019, first: 2020, last: 2026, counts: {} },
        packet,
    );
    request.mockImplementationOnce(async () => {
        vi.advanceTimersByTime(18);
        return new Response(view);
    });
    const snapshot = await api.snapshot({ budgetFloor: 2019 });
    expect(snapshot).toMatchObject({ transactions: [], transfers: [], transactionsTotal: 100 });
    expect(durations.fetch).toBe(18);
    expect(cursors.has(snapshot)).toBe(false);
});

it("restores chronological seed order without inventing revision or cursor metadata", async () => {
    const rows = Uint8Array.from(
        atob(
            "TUZLTAFkAgQKMjAyNi0wMi0wMWQG0KfQsNC5AAAGbWFudWFsAAABCgIAAQIBA2FiYwADUlVCBDEyMzQBE2h0dHBzOi8vZXhhbXBsZS5vcmcAAAIKMjAyNi0wMi0wMfUBBtCn0LDQuQAABm1hbnVhbAAAAAIAAAABBAAAAAEGAQNhYmMK9QEAAQEyZA==",
        ),
        (c) => c.charCodeAt(0),
    );
    const headers = { "Content-Type": snapshotMedia };
    const body = {
        ...metadata,
        transfers: [],
        groups: [{ id: 1, name: "Food", sort: 1, kind: "expense" }],
    };
    request.mockResolvedValueOnce(new Response(frame("MFKS", body, rows), { headers }));
    const snapshot = await api.snapshot({ light: true, limit: 2 });
    expect(snapshot.transactions).toMatchObject([
        { id: 1, amount: -123 },
        { id: 2, amount: 50, currency: "RUB" },
    ]);
    expect(cursors.has(snapshot)).toBe(false);
    expect(revisions.has(snapshot)).toBe(false);
    const invalid = frame("MFKS", body, rows);
    invalid[new TextDecoder().decode(invalid).indexOf("Food")] = 255;
    request.mockResolvedValueOnce(new Response(invalid, { headers }));
    await expect(api.snapshot({ light: true })).rejects.toThrow();
    rows[5] = 1;
    request.mockResolvedValueOnce(
        new Response(frame("MFKS", { ...body, transactionsTotal: 1 }, rows), { headers }),
    );
    await expect(api.snapshot({ light: true })).rejects.toThrow("Inconsistent transaction count");
});

it("derives the exact next page key only when more rows remain", async () => {
    request.mockImplementation(async () => Response.json({ rows: [], total: 6 }));
    const base = { ...metadata, transactions: [], transfers: [] };
    for (const [total, next] of [
        [6, "/api/transactions?limit=3&offset=5"],
        [5, undefined],
        [4, undefined],
    ] as const) {
        const snapshot = { ...base, transactionsTotal: total };
        revisions.set(snapshot, "8");
        expect(await api.transactions({ limit: 3, offset: 2, snapshot })).toEqual({
            rows: [],
            total: 6,
        });
        expect(cache).toHaveBeenLastCalledWith(url, null, "8", snapshot, next);
    }
    await api.transactions({ limit: 3, offset: 2 });
    expect(cache).toHaveBeenLastCalledWith(url, null, undefined, undefined, undefined);
});

it("advertises delta support only with both worker and cached bytes", async () => {
    const base = { data: packet.buffer, etag: "tag", save };
    request.mockImplementation(async () => Response.json({ rows: [], total: 0 }));
    vi.stubGlobal("Worker", undefined);
    cache.mockResolvedValueOnce(base);
    await readLedgerPage(url);
    vi.stubGlobal("Worker", class {});
    await readLedgerPage(url);
    cache.mockResolvedValueOnce(base);
    await readLedgerPage(url);
    expect(request.mock.calls.map(([, options]) => options?.headers)).toEqual([
        { Accept: media, "If-None-Match": "tag" },
        { Accept: media },
        { Accept: media, "If-None-Match": "tag", "X-Monori-Delta": "1" },
    ]);
    expect(save).not.toHaveBeenCalled();
});

it("keeps HTTP errors and JSON fallback intact when there is no cached base", async () => {
    request
        .mockResolvedValueOnce(new Response(null, { status: 304, statusText: "Not Modified" }))
        .mockResolvedValueOnce(
            Response.json(
                { rows: [], total: 4 },
                { headers: { "Content-Type": "application/vnd.monori.delta" } },
            ),
        );
    await expect(readLedgerPage(url)).rejects.toThrow("304 Not Modified");
    expect(await readLedgerPage(url)).toEqual({ rows: [], total: 4 });
});

it("never retries a failed delta under a replacement login", async () => {
    localStorage.setItem("monori_token", "old");
    cache.mockResolvedValueOnce({ data: packet.buffer, etag: "tag", save });
    request.mockResolvedValueOnce(
        new Response("broken", { headers: { "Content-Type": "application/vnd.monori.delta" } }),
    );
    vi.stubGlobal(
        "Worker",
        class {
            onerror!: () => void;
            terminate() {}
            postMessage() {
                localStorage.setItem("monori_token", "new");
                this.onerror();
            }
        },
    );
    await expect(readLedgerPage(url)).rejects.toThrow("Ledger worker failed");
    expect(request).toHaveBeenCalledOnce();
    expect(save).not.toHaveBeenCalled();
});

it("keeps native page bytes for report handoff and saves fresh pages even without a revision", async () => {
    const postMessage = vi.fn();
    vi.stubGlobal(
        "Worker",
        class {
            postMessage = postMessage;
            terminate() {}
        },
    );
    cache.mockResolvedValueOnce({ save });
    request.mockResolvedValueOnce(new Response(packet, { headers: { "Content-Type": media } }));
    const page = await readLedgerPage(url);
    expect(save).toHaveBeenCalledExactlyOnceWith(packet.buffer, null);
    expect(revisions.has(page)).toBe(false);
    const native = packets.get(page)!;
    const ledger = new Ledger([]);
    try {
        addReportPage(ledger, native, true);
        const basis = { book: "{}", grid: "[]", balances: "[]" };
        expect(() => reportBasis(ledger, basis)).toThrow(PendingReport);
        expect(postMessage).toHaveBeenCalledWith({ ...basis, pages: [packet] }, [packet.buffer]);
    } finally {
        stopReports();
        native.free();
        ledger.free();
    }
});
