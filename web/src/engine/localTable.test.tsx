import { expect, vi, it, afterEach } from "vitest";
import { Ledger, LedgerPage } from "../../mfk/mfk_wasm.js";
import App from "../App.js";
import { MemoryRouter } from "react-router-dom";
import { Suspense } from "react";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import TransactionsPage from "../pages/TransactionsPage.js";
import { buildSnapshot, resetStore, renderUI } from "../test/render.js";
import { useStore } from "../store.js";
import { packets, ledgerRows, revisions, registerSeed, nativeSnapshots } from "./ledger.js";
import { localTables, saveTable, restoreTable } from "./localTable.js";
import { ledgerTable } from "./ledgerTable.js";
import { PendingReport } from "./reportWorker.js";
import { localWindow } from "../ledgerCache.js";
import { api } from "../api.js";

vi.mock(import("../ledgerCache.js"), async (load) => ({ ...(await load()), localWindow: vi.fn() }));
const packet = Uint8Array.from(
    atob(
        "TUZLTAJkAgQKMjAyNi0wMi0wMWQBZAFkBtCn0LDQuQAABm1hbnVhbAAAAQoCAAECAQNhYmMAA1JVQgQxMjM0ARNodHRwczovL2V4YW1wbGUub3JnAAACCjIwMjYtMDItMDH1AQH1AQH1AQbQp9Cw0LkAAAZtYW51YWwAAAACAAAAAQQAAAABBgEDYWJjCvUBAAEBMmQ=",
    ),
    (c) => c.charCodeAt(0),
);
const rows = ledgerRows.parse(new LedgerPage(packet).window(0, 2));
const index = new Ledger([...rows].reverse());
const storage = vi.mocked(localWindow);
async function wait(read: () => unknown) {
    try {
        read();
        throw new Error("Expected Suspense");
    } catch (error) {
        if (!(error instanceof PendingReport)) throw error;
        await error;
    }
}
afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    storage.mockReset();
    localStorage.clear();
    resetStore();
});
it("rehydrates a bounded window, reuses it and falls back once on eviction", async () => {
    const seed = buildSnapshot({ transactions: [rows[0]!], transactionsTotal: 2 });
    const hydrate = vi.fn<() => Promise<void>>().mockResolvedValue();
    expect(await restoreTable("token", "1", seed, 5000, hydrate)).toBeUndefined();
    await saveTable("token", "1", index, 2);
    const bytes = storage.mock.calls.at(-1)![4]!.buffer;
    storage.mockResolvedValue(bytes);
    expect(
        await restoreTable("token", "1", { ...seed, transactionsTotal: 3 }, 5000, hydrate),
    ).toBeUndefined();
    const local = (await restoreTable("token", "1", seed, 5000, hydrate))!;
    const view = ledgerTable(index, {}, [], local);
    expect(view.slice(0, 1)[0]?.key).toBe("t2");
    const start = new DataView(LedgerPage.record_layout(packet).buffer).getUint32(44, true);
    storage.mockResolvedValueOnce(packet.slice(start).buffer);
    await wait(() => view.slice(0, 2));
    expect(view.slice(0, 2).map((row) => row.key)).toEqual(["t2", "t1"]);
    expect(storage).toHaveBeenLastCalledWith(
        "token",
        "1",
        "/api/transactions?limit=5000&offset=1",
        [1],
    );
    const evicted = (await restoreTable("token", "1", seed, 5000, hydrate))!;
    storage.mockResolvedValueOnce(undefined);
    await wait(() => evicted.window(1, 2));
    await evicted.resume();
    expect(hydrate).toHaveBeenCalledOnce();
});

function stage() {
    resetStore();
    window.history.replaceState({}, "", "/transactions");
    localStorage.setItem("monori_ledger_storage", "sqlite");
    localStorage.setItem("monori_token", "token");
    const layout = new DataView(LedgerPage.record_layout(packet).buffer);
    const template = packet.slice(8, layout.getUint32(44, true));
    const bytes = Uint8Array.from([
        ...packet.slice(0, 5),
        102,
        100,
        ...Array.from({ length: 100 }, (_, i) => {
            const value = (102 - i) * 2;
            return [...(value < 128 ? [value] : [(value % 128) + 128, 1]), ...template];
        }).flat(),
    ]);
    const page = new LedgerPage(bytes);
    const seed = ledgerRows.parse(page.window(0, 100)).reverse();
    const snapshot = buildSnapshot({ transactions: seed, transactionsTotal: 102 });
    registerSeed(snapshot.transactions, page);
    revisions.set(snapshot, "42");
    useStore.setState({ snapshot, hiddenTx: null, tabs: [] });
    return snapshot;
}

it("reuses the default table and completes older history before an edit", async () => {
    const snapshot = stage();
    const older = packet.slice();
    older[5] = 102;
    const page = { total: 102, rows };
    packets.set(page, new LedgerPage(older));
    revisions.set(page, "42");
    const fetch = vi.spyOn(api, "transactions").mockResolvedValue(page);
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    expect(nativeSnapshots.has(useStore.getState().snapshot!)).toBe(true);
    const saved = storage.mock.calls.at(-1)![4]!.buffer;
    storage.mockResolvedValue(saved);
    const warm = stage();
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    expect(localTables.has(warm)).toBe(true);
    expect(fetch).toHaveBeenCalledOnce();
    packets.set(page, new LedgerPage(older));
    vi.spyOn(api, "patchTx").mockResolvedValue({ ok: true });
    await useStore.getState().updateTransaction(1, { comment: "changed" });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(useStore.getState().snapshot?.transactions[0]?.comment).toBe("changed");
    expect(snapshot.transactions).toHaveLength(100);
});

it("waits for the replacement revision before patching a row outside the seed", async () => {
    const replacement = stage();
    revisions.set(replacement, "43");
    const seed = stage();
    await saveTable(
        "token",
        "42",
        new Ledger([...rows.slice().reverse(), ...seed.transactions]),
        102,
    );
    storage.mockResolvedValue(storage.mock.calls.at(-1)![4]!.buffer);
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    const older = packet.slice();
    older[5] = 102;
    const page = { total: 102, rows };
    packets.set(page, new LedgerPage(older));
    revisions.set(page, "43");
    let release!: (value: typeof page) => void;
    const delayed = new Promise<typeof page>((resolve) => {
        release = resolve;
    });
    vi.spyOn(api, "snapshot").mockResolvedValue(replacement);
    const fetch = vi
        .spyOn(api, "transactions")
        .mockResolvedValueOnce(page)
        .mockReturnValueOnce(delayed);
    const patch = vi.spyOn(api, "patchTx").mockResolvedValue({ ok: true });
    const edit = useStore.getState().updateTransaction(1, { comment: "changed" });
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(patch).not.toHaveBeenCalled();
    release(page);
    await edit;
    expect(patch).toHaveBeenCalledOnce();
    expect(useStore.getState().snapshot?.transactions[0]?.comment).toBe("changed");
});

it("returns to the cached table after a failed filter and retries hydration", async () => {
    const seed = stage();
    await saveTable(
        "token",
        "42",
        new Ledger([...rows.slice().reverse(), ...seed.transactions]),
        102,
    );
    storage.mockResolvedValue(storage.mock.calls.at(-1)![4]!.buffer);
    const fetch = vi.spyOn(api, "transactions").mockRejectedValue(new Error("offline"));
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    renderUI(
        <Suspense fallback={null}>
            <TransactionsPage />
        </Suspense>,
    );
    fireEvent.change(screen.getByPlaceholderText("Search description or comment"), {
        target: { value: "tea" },
    });
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    expect(localTables.has(seed)).toBe(true);
    expect(useStore.getState().toast?.title).toBe("Failed to load older transactions");
    fireEvent.click(await screen.findByText("Retry loading history"));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    fireEvent.click(await screen.findByText("Back to cached transactions"));
    const input = screen.getByPlaceholderText("Search description or comment");
    expect(input).toHaveValue("");
    expect(fetch).toHaveBeenCalledTimes(2);
    const older = packet.slice();
    older[5] = 102;
    const page = { total: 102, rows };
    packets.set(page, new LedgerPage(older));
    revisions.set(page, "42");
    fireEvent.change(input, { target: { value: "tea" } });
    const retry = await screen.findByText("Retry loading history");
    fetch.mockResolvedValueOnce(page);
    fireEvent.click(retry);
    await waitFor(() => expect(nativeSnapshots.has(useStore.getState().snapshot!)).toBe(true));
    expect(fetch).toHaveBeenCalledTimes(4);
    await waitFor(() =>
        expect(screen.getByPlaceholderText("Search description or comment")).toHaveValue("tea"),
    );
});

it("cancels a pending edit without rejecting on logout", async () => {
    const seed = stage();
    await saveTable(
        "token",
        "42",
        new Ledger([...rows.slice().reverse(), ...seed.transactions]),
        102,
    );
    storage.mockResolvedValue(storage.mock.calls.at(-1)![4]!.buffer);
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    const patch = vi.spyOn(api, "patchTx");
    vi.spyOn(api, "transactions").mockImplementationOnce(async () => {
        useStore.getState().logout();
        throw new Error("cancelled");
    });
    await expect(
        useStore.getState().updateTransaction(1, { comment: "changed" }),
    ).resolves.toBeUndefined();
    expect(patch).not.toHaveBeenCalled();
    expect(useStore.getState().snapshot).toBeNull();
});

it("reports failed edits and allows the next route to retry the ledger", async () => {
    const seed = stage();
    await saveTable(
        "token",
        "42",
        new Ledger([...rows.slice().reverse(), ...seed.transactions]),
        102,
    );
    storage.mockResolvedValue(storage.mock.calls.at(-1)![4]!.buffer);
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    const fetch = vi.spyOn(api, "transactions").mockRejectedValue(new Error("offline"));
    const patch = vi.spyOn(api, "patchTx");
    await useStore.getState().updateTransaction(1, { comment: "changed" });
    expect(patch).not.toHaveBeenCalled();
    expect(useStore.getState().toast?.title).toBe("Transaction was not saved");
    vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    vi.spyOn(useStore.getState(), "checkAuth").mockResolvedValue();
    useStore.setState({
        authChecked: true,
        loading: false,
        user: { id: 1, email: "user@example.com", isAdmin: false },
        toast: null,
    });
    renderUI(
        <MemoryRouter initialEntries={["/accounts"]}>
            <App theme="light" onThemeChange={() => {}} />
        </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("Retry loading history"));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Retry loading history")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Settings" }));
    expect(await screen.findByText("Log out")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
});
it("ignores a rejected index and a session change while a cached projection opens", async () => {
    const snapshot = stage();
    storage.mockRejectedValue(new Error("storage disabled"));
    const older = packet.slice();
    older[5] = 102;
    const page = { total: 102, rows };
    packets.set(page, new LedgerPage(older));
    revisions.set(page, "42");
    const fetch = vi.spyOn(api, "transactions").mockResolvedValue(page);
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    expect(localTables.has(snapshot)).toBe(false);
    expect(nativeSnapshots.has(useStore.getState().snapshot!)).toBe(true);
    stage();
    storage.mockImplementationOnce(async () => {
        localStorage.clear();
        return undefined;
    });
    await useStore.getState().fillTransactions(undefined, undefined, "staged");
    expect(fetch).toHaveBeenCalledOnce();
});
