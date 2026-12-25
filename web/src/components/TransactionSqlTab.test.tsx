import { addFilter } from "../test/transactionFilter.js";
import TransactionSqlTab from "./TransactionSqlTab.jsx";
import { localTables, LocalTable } from "../engine/localTable.js";
import { expect, it, vi, beforeEach, afterEach } from "vitest";
import {
    act,
    fireEvent,
    renderUI,
    resetStore,
    screen,
    seed,
    tx,
    waitFor,
    setPath,
} from "../test/render.jsx";
import { useStore } from "../store.js";
import TabHost from "./TabHost.jsx";
import TransactionsPage from "../pages/TransactionsPage.jsx";

const send = vi.fn(),
    terminate = vi.fn();
let reply: (data: unknown) => void;
let reject: () => void;
beforeEach(() => {
    resetStore();
    setPath("/demo/transactions");
    seed({ transactions: [tx(1), tx(2)] });
    vi.stubGlobal(
        "Worker",
        class {
            onmessage?: (e: { data: unknown }) => void;
            onerror?: () => void;
            postMessage(data: unknown) {
                send(data);
                reply = (data) => this.onmessage?.({ data });
                reject = () => this.onerror?.();
            }
            terminate = terminate;
        },
    );
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
    vi.useRealTimers();
});
async function open() {
    const { user } = renderUI(
        <>
            <TransactionsPage />
            <TabHost />
        </>,
    );
    await addFilter(user, "SQL");
    return user;
}
it("applies worker IDs and keeps the previous selection through errors, cancel and stale replies", async () => {
    const user = await open();
    await user.click(screen.getByText("Top 10 expenses"));
    await user.click(screen.getByText("Run SQL"));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ rows: [tx(1), tx(2)] }));
    act(() => reply({ ids: new Set([2]) }));
    expect(screen.queryByText("tx 1")).not.toBeInTheDocument();
    const editor = screen.getByLabelText("SQL filter query");
    fireEvent.change(editor, { target: { value: "broken" } });
    fireEvent.keyDown(editor, { key: "Enter", metaKey: true });
    await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
    act(() => reply({ error: "Invalid statement" }));
    expect(screen.getByText("Invalid statement")).toBeVisible();
    await user.click(screen.getByText("Run SQL"));
    await user.click(screen.getByText("Cancel"));
    act(() => reply({ ids: new Set([1]) }));
    expect(screen.queryByText("tx 1")).not.toBeInTheDocument();
    await user.click(screen.getByText("Run SQL"));
    act(() => reject());
    expect(screen.getByText(/Unable to run SQLite/)).toBeVisible();
    await user.click(screen.getByText("Run SQL"));
    act(() => {
        useStore.setState({ hiddenTx: [tx(3, { hidden: true })] });
        reply({ ids: new Set([1]) });
    });
    expect(screen.getByText(/Transactions changed/)).toBeVisible();
    await user.click(screen.getByText("Clear filter"));
    expect(screen.getByText("tx 1")).toBeInTheDocument();
    expect(terminate).toHaveBeenCalledTimes(5);
});
it("refuses partial history and terminates expensive work", async () => {
    const user = await open();
    act(() => useStore.setState({ txProgress: { total: 20, loaded: 2 } }));
    await user.click(screen.getByText("Run SQL"));
    expect(await screen.findByText(/Full history/)).toBeVisible();
    expect(send).not.toHaveBeenCalled();
    act(() => useStore.setState({ txProgress: null }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.click(screen.getByText("Run SQL"));
    await act(async () => vi.advanceTimersByTimeAsync(10001));
    expect(screen.getByText(/Query timed out/)).toBeVisible();
    expect(terminate).toHaveBeenCalledOnce();
});
it("recovers when a worker cannot start", async () => {
    vi.stubGlobal("Worker", undefined);
    const user = await open();
    await user.click(screen.getByText("Run SQL"));
    expect(await screen.findByText(/Could not load/)).toBeVisible();
});

it("shows analytics separately from the ledger", async () => {
    const user = await open();
    await user.click(screen.getByText("Totals by currency"));
    await user.click(screen.getByText("Run SQL"));
    await waitFor(() => expect(send).toHaveBeenCalledOnce());
    act(() =>
        reply({ columns: ["currency", "total"], rows: [["RUB", "-20.00"]], truncated: false }),
    );
    expect(screen.getByText("-20.00")).toBeVisible();
    expect(screen.getByText(/Results · 1/)).toBeVisible();
    await user.click(screen.getByText("Run SQL"));
    act(() =>
        reply({
            columns: ["amount"],
            rows: Array.from({ length: 200 }, (_, i) => [String(i)]),
            truncated: true,
        }),
    );
    expect(screen.getByText(/First 200 rows/)).toBeVisible();
    expect(useStore.getState().sqlFilter).toBeNull();
});
it("handles shortcuts, draft state, and resting a filter while inspecting results", async () => {
    const user = await open();
    const editor = screen.getByLabelText("SQL filter query");
    expect(editor).toHaveAttribute("spellcheck", "false");
    const change = (value: string) => fireEvent.change(editor, { target: { value } });
    const shortcut = (key = "Enter", ctrlKey = true) => fireEvent.keyDown(editor, { key, ctrlKey });
    change("   ");
    expect(screen.getByText("Run SQL").closest("button")).toBeDisabled();
    shortcut();
    await user.click(screen.getByText("Top 10 expenses"));
    expect(editor).toHaveTextContent("LIMIT 10");
    expect(shortcut("x")).toBe(true);
    expect(shortcut("Enter", false)).toBe(true);
    expect(shortcut()).toBe(false);
    shortcut();
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    act(() => reply({ ids: new Set([2]) }));
    expect(screen.queryByText(/Draft not applied/)).toBeNull();
    change("SELECT 1");
    expect(screen.getByText(/Draft not applied/)).toBeVisible();
    await user.click(screen.getByText("Run SQL"));
    act(() => reply({ columns: ["x"], rows: [["42"]], truncated: false }));
    expect(screen.queryByText(/Draft not applied/)).toBeNull();
    expect(screen.getByText("42")).toBeVisible();
    await user.click(screen.getByText("Run SQL"));
    expect(screen.queryByText("42")).toBeNull();
    act(() => reply({ error: "Bad query" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Bad query");
    await user.click(screen.getByText("Run SQL"));
    expect(screen.queryByRole("alert")).toBeNull();
    act(() => reply({ error: "Bad query" }));
    change("SELECT 2");
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByText("Run SQL"));
    act(() => reply({ columns: ["x"], rows: [["42"]], truncated: false }));
    change("SELECT 3");
    expect(screen.queryByText("42")).toBeNull();
});
it("terminates on unmount, clears the timer and ignores a late worker error", async () => {
    const { unmount } = renderUI(<TransactionSqlTab onClose={vi.fn()} />);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await act(async () => {
        fireEvent.click(screen.getByText("Run SQL"));
    });
    const clear = vi.spyOn(globalThis, "clearTimeout");
    unmount();
    expect(terminate).toHaveBeenCalledOnce();
    expect(clear).toHaveBeenCalled();
    clear.mockRestore();
});
it("waits for the local index, loads hidden rows once and drops cancelled requests", async () => {
    const snapshot = useStore.getState().snapshot!;
    const resume = vi.fn(async () => {
        localTables.delete(snapshot);
    });
    localTables.set(
        snapshot,
        new LocalTable(
            { total: 2, facets: null, summary: null, bounds: [] },
            new BigInt64Array(),
            new Uint32Array(),
            "",
            "",
            [],
            1,
            resume,
        ),
    );
    const hidden = tx(3, { hidden: true });
    const loadHiddenTx = vi.fn(async () => {
        useStore.setState({ hiddenTx: [hidden] });
    });
    useStore.setState({ hiddenTx: null, loadHiddenTx });
    const { user } = renderUI(<TransactionSqlTab onClose={vi.fn()} />);
    await user.click(screen.getByText("Run SQL"));
    await waitFor(() => expect(send).toHaveBeenCalledOnce());
    expect(resume).toHaveBeenCalledOnce();
    expect(loadHiddenTx).toHaveBeenCalledOnce();
    await user.click(screen.getByText("Cancel"));
    act(() => reject());
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByText("Run SQL"));
    expect(loadHiddenTx).toHaveBeenCalledOnce();
    act(() => {
        useStore.setState({ snapshot: { ...snapshot } });
        reply({ ids: new Set([1]) });
    });
    expect(screen.getByText(/Transactions changed/)).toBeVisible();
    const lookup = vi.spyOn(localTables, "get");
    useStore.setState({ snapshot: null });
    await user.click(screen.getByText("Run SQL"));
    expect(await screen.findByText(/Full history/)).toBeVisible();
    expect(lookup).not.toHaveBeenCalled();
    lookup.mockRestore();
});
it("stops loading hidden rows on cancel", async () => {
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
        finish = resolve;
    });
    const loadHiddenTx = vi.fn(() => pending);
    useStore.setState({ hiddenTx: null, loadHiddenTx });
    const { user } = renderUI(<TransactionSqlTab onClose={vi.fn()} />);
    await user.click(screen.getByText("Run SQL"));
    await user.click(screen.getByText("Cancel"));
    useStore.setState({ hiddenTx: [] });
    await act(async () => finish());
    expect(send).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
});
it("does not request hidden rows after cancelling index hydration", async () => {
    const snapshot = useStore.getState().snapshot!;
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
        finish = resolve;
    });
    localTables.set(
        snapshot,
        new LocalTable(
            { total: 2, facets: null, summary: null, bounds: [] },
            new BigInt64Array(),
            new Uint32Array(),
            "",
            "",
            [],
            1,
            () => pending,
        ),
    );
    const loadHiddenTx = vi.fn(async () => {});
    useStore.setState({ hiddenTx: null, loadHiddenTx });
    const { user } = renderUI(<TransactionSqlTab onClose={vi.fn()} />);
    await user.click(screen.getByText("Run SQL"));
    await user.click(screen.getByText("Cancel"));
    await act(async () => finish());
    expect(loadHiddenTx).not.toHaveBeenCalled();
});
it.each(["lost snapshot", "unavailable hidden rows"])(
    "rejects %s after loading history",
    async (reason) => {
        useStore.setState({
            hiddenTx: null,
            loadHiddenTx: async () => {
                if (reason === "lost snapshot") useStore.setState({ snapshot: null, hiddenTx: [] });
            },
        });
        const { user } = renderUI(<TransactionSqlTab onClose={vi.fn()} />);
        await user.click(screen.getByText("Run SQL"));
        expect(await screen.findByText(/Full history/)).toBeVisible();
        expect(send).not.toHaveBeenCalled();
    },
);
