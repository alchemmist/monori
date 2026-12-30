import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { useStore } from "./store.js";
import { firstRows, restartPaging, TX_CHUNK } from "./store/paging.js";
import { buildSnapshot, tx, resetStore } from "./test/render.js";
import { revisions } from "./engine/ledger.js";
import type { TransactionPage } from "./types.js";

const native = vi.hoisted(() => ({
    append: vi.fn(),
    restore: vi.fn(),
    save: vi.fn(),
    report: vi.fn(),
    packet: vi.fn(),
    seed: vi.fn(),
    publish: vi.fn(),
}));
vi.mock("./engine/localTable.js", () => ({
    localTables: new WeakMap(),
    restoreTable: native.restore,
    saveTable: native.save,
}));
vi.mock("./engine/reportWorker.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./engine/reportWorker.js")>()),
    addReportPage: native.report,
}));
vi.mock("./engine/ledger.js", async (importOriginal) => ({
    ...(await importOriginal<typeof import("./engine/ledger.js")>()),
    takeSeed: native.seed,
    peekSeed: native.seed,
    nativeSnapshot: native.publish,
    packets: { get: native.packet, delete: vi.fn() },
}));
const ledger = { append: native.append };
function start(length = firstRows.limit, remaining = 1) {
    const snapshot = buildSnapshot({
        transactions: Array.from({ length }, (_, i) => tx(i + 1)),
        transactionsTotal: length + remaining,
    });
    revisions.set(snapshot, "revision");
    useStore.setState({ snapshot, tabs: [], hiddenTx: null });
    return snapshot;
}
function packet(total: number, count: number, revision = "revision") {
    const page: TransactionPage = { total, rows: [] };
    revisions.set(page, revision);
    const data = { count: () => count };
    native.packet.mockReturnValueOnce(data);
    return { page, data };
}
beforeEach(() => {
    resetStore();
    localStorage.setItem("monori_token", "owner");
    localStorage.setItem("monori_ledger_storage", "sqlite");
    native.restore.mockResolvedValue(undefined);
    native.save.mockResolvedValue(undefined);
    native.seed.mockReturnValue(ledger);
    native.publish.mockImplementation((snapshot: ReturnType<typeof buildSnapshot>) => ({
        ...snapshot,
    }));
});
afterEach(() => {
    vi.restoreAllMocks();
    vi.resetAllMocks();
    localStorage.removeItem("monori_token");
    localStorage.removeItem("monori_ledger_storage");
});
it.each([
    "missing token",
    "empty token",
    "no revision",
    "small seed",
    "no native seed",
    "memory storage",
])("does not restore a persisted table with %s", async (reason) => {
    const snapshot = start(reason === "small seed" ? 3 : firstRows.limit);
    if (reason === "missing token") localStorage.removeItem("monori_token");
    if (reason === "empty token") localStorage.setItem("monori_token", "");
    if (reason === "no revision") revisions.delete(snapshot);
    if (reason === "no native seed") native.seed.mockReturnValue(undefined);
    if (reason === "memory storage") localStorage.removeItem("monori_ledger_storage");
    const request = vi.spyOn(api, "transactions").mockRejectedValue(new Error("Offline"));
    await useStore.getState().fillTransactions(restartPaging(), undefined, "staged");
    expect(request).toHaveBeenCalledOnce();
    expect(native.restore).not.toHaveBeenCalled();
});
it("publishes a staged native window and saves only the complete revision", async () => {
    const total = firstRows.limit + TX_CHUNK + 1;
    const snapshot = start(firstRows.limit, TX_CHUNK + 1);
    const first = packet(total, TX_CHUNK);
    const last = packet(total, 1);
    const read = vi
        .spyOn(api, "transactions")
        .mockResolvedValueOnce(first.page)
        .mockResolvedValueOnce(last.page);
    await useStore.getState().fillTransactions(restartPaging(), undefined, "staged");
    expect(native.restore).toHaveBeenCalledOnce();
    expect(read).toHaveBeenLastCalledWith({ limit: TX_CHUNK, offset: total - 1, snapshot });
    expect(native.report.mock.calls).toEqual([
        [ledger, first.data],
        [ledger, last.data],
    ]);
    expect(native.append.mock.calls).toEqual([[first.data], [last.data]]);
    expect(native.publish).toHaveBeenNthCalledWith(
        1,
        snapshot,
        ledger,
        total,
        expect.objectContaining({ loaded: total - 1 }),
    );
    const progress = native.publish.mock.calls[0]![3] as { current: () => number };
    expect(progress.current()).toBe(total);
    expect(native.save).toHaveBeenCalledExactlyOnceWith("owner", "revision", ledger, total);
    expect(useStore.getState().txProgress).toBeNull();
});
it.each([null, "Reload failed"])(
    "restarts a mismatched native revision and handles reload result %s",
    async (error) => {
        start();
        const { page } = packet(firstRows.limit + 1, 1, "newer");
        vi.spyOn(api, "transactions").mockResolvedValue(page);
        const reload = vi.spyOn(useStore.getState(), "load").mockResolvedValue(error);
        const notify = vi.spyOn(useStore.getState(), "notify");
        await useStore.getState().fillTransactions(restartPaging(), undefined, "staged");
        expect(reload).toHaveBeenCalledExactlyOnceWith({
            preserveView: true,
            ledgerEntry: true,
            retryRevision: false,
        });
        expect(native.append).not.toHaveBeenCalled();
        if (error !== null)
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ content: `Error: ${error}` }),
            );
        else expect(notify).not.toHaveBeenCalled();
    },
);
it("rejects a truncated native packet before appending or saving it", async () => {
    start();
    const { page } = packet(firstRows.limit + 1, 0);
    vi.spyOn(api, "transactions").mockResolvedValue(page);
    const notify = vi.spyOn(useStore.getState(), "notify");
    await useStore.getState().fillTransactions(restartPaging(), undefined, "staged");
    expect(native.append).not.toHaveBeenCalled();
    expect(native.save).not.toHaveBeenCalled();
    expect(notify).toHaveBeenCalledWith(
        expect.objectContaining({ content: "Error: Ledger changed during refresh" }),
    );
});
