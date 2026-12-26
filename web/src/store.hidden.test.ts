import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { resetStoreForTests, useStore } from "./store.js";
import { buildSnapshot, tx as makeTx } from "./test/render.js";
import type { Snapshot, Transaction } from "./types.js";

const tx = (id: number, date = "2026-01-05T00:00:00"): Transaction =>
    makeTx(id, {
        date,
        amount: -100 * id,
        description: `tx ${id}`,
        hidden: false,
    });

const flush = () => new Promise((r) => setTimeout(r, 0));

const withoutTransactionsTotal = (snapshot: Snapshot): Snapshot => {
    const copy = { ...snapshot };
    delete copy.transactionsTotal;
    return copy;
};

beforeEach(() => {
    useStore.setState({
        snapshot: buildSnapshot({
            accounts: [],
            groups: [],
            categories: [],
            budgets: [],
            connections: [],
            transactions: [tx(1, "2026-01-01T00:00:00"), tx(2), tx(3, "2026-02-01T00:00:00")],
            transactionsTotal: 3,
        }),
        hiddenTx: null,
        toast: null,
    });
});

afterEach(() => {
    localStorage.removeItem("monori_token");
    vi.restoreAllMocks();
});

describe("hiding transactions", () => {
    it("reset clears pending visibility patch chains", async () => {
        let resolveFirst: (value: object) => void;
        const patch = vi
            .spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((resolve) => {
                    resolveFirst = resolve;
                }),
            )
            .mockResolvedValueOnce({});
        const snapshot = useStore.getState().snapshot;

        useStore.getState().hideTx(2);
        await vi.waitFor(() => expect(patch).toHaveBeenCalledOnce());
        resetStoreForTests();
        useStore.setState({ snapshot, hiddenTx: null });

        useStore.getState().hideTx(2);

        await vi.waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
        resolveFirst!({});
    });

    it("hideTx moves the row out of the snapshot and patches the server", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});

        useStore.getState().hideTx(2);

        const s = useStore.getState();
        expect(s.snapshot!.transactions.map((t) => t.id)).toEqual([1, 3]);
        expect(s.snapshot!.transactionsTotal).toBe(2);
        expect(s.hiddenTx!.map((t) => t.id)).toEqual([2]);
        expect(s.hiddenTx![0]!.hidden).toBe(true);
        await flush();
        expect(api.patchTx).toHaveBeenCalledWith(2, { hidden: true });
    });

    it("keeps hidden rows in canonical date order", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        useStore.setState({
            hiddenTx: [{ ...tx(9, "2026-02-01T00:00:00"), hidden: true }],
        });

        useStore.getState().hideTx(1);

        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([1, 9]);
    });

    it("changes visibility locally in the demo without patching the server", async () => {
        window.history.replaceState({}, "", "/demo");
        const patch = vi.spyOn(api, "patchTx");

        useStore.getState().hideTx(2);
        useStore.getState().unhideTx(2);
        await flush();

        expect(patch).not.toHaveBeenCalled();
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        window.history.replaceState({}, "", "/");
    });

    it("unhideTx puts the row back in canonical date order", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});

        useStore.getState().hideTx(2);
        useStore.getState().unhideTx(2);

        const s = useStore.getState();
        expect(s.snapshot!.transactions.map((t) => t.id)).toEqual([1, 2, 3]);
        expect(s.snapshot!.transactions[1]!.hidden).toBe(false);
        expect(s.snapshot!.transactionsTotal).toBe(3);
        expect(s.hiddenTx).toEqual([]);
        await flush();
        expect(api.patchTx).toHaveBeenLastCalledWith(2, { hidden: false });
    });

    it("a rapid hide then unhide reaches the server in that order", async () => {
        const calls: Array<boolean | undefined> = [];
        let releaseFirst: (value: { ok?: boolean }) => void = () => undefined;
        vi.spyOn(api, "patchTx").mockImplementation((_id, patch) => {
            calls.push(patch.hidden);
            if (calls.length === 1) return new Promise((r) => (releaseFirst = r));
            return Promise.resolve({});
        });

        useStore.getState().hideTx(2);
        useStore.getState().unhideTx(2);
        await flush();

        // the unhide PATCH waits behind the unresolved hide PATCH
        expect(calls).toEqual([true]);
        releaseFirst({});
        await flush();
        expect(calls).toEqual([true, false]);
    });

    it("hiding an unknown id is a no-op", async () => {
        const patch = vi.spyOn(api, "patchTx").mockResolvedValue({});

        useStore.getState().hideTx(99);
        useStore.getState().unhideTx(99);
        await flush();

        expect(useStore.getState().snapshot!.transactions).toHaveLength(3);
        expect(patch).not.toHaveBeenCalled();
    });

    it("loadHiddenTx replaces the local list with the server truth", async () => {
        vi.spyOn(api, "hiddenTx").mockResolvedValue({
            total: 1,
            rows: [{ ...tx(9), hidden: true }],
        });

        await useStore.getState().loadHiddenTx();

        expect(useStore.getState().hiddenTx!.map((t) => t.id)).toEqual([9]);
    });

    it("loadHiddenTx pages through more rows than one request returns", async () => {
        const spy = vi
            .spyOn(api, "hiddenTx")
            .mockResolvedValueOnce({ total: 2, rows: [{ ...tx(9), hidden: true }] })
            .mockResolvedValueOnce({
                total: 2,
                rows: [{ ...tx(8, "2026-03-01T00:00:00"), hidden: true }],
            });

        await useStore.getState().loadHiddenTx();

        expect(spy).toHaveBeenNthCalledWith(1, 0);
        expect(spy).toHaveBeenNthCalledWith(2, 1);
        expect(useStore.getState().hiddenTx!.map((t) => t.id)).toEqual([9, 8]);
    });

    it("a stale hidden-list response cannot overwrite a newer hide", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        let releaseLoad: (value: { total: number; rows: Transaction[] }) => void;
        const hidden = {
            ...useStore.getState().snapshot!.transactions.find((row) => row.id === 2)!,
            hidden: true,
        };
        const read = vi
            .spyOn(api, "hiddenTx")
            .mockReturnValueOnce(new Promise((r) => (releaseLoad = r)))
            .mockResolvedValue({ total: 1, rows: [hidden] });

        const loading = useStore.getState().loadHiddenTx();
        useStore.getState().hideTx(2);
        releaseLoad!({ total: 0, rows: [] });
        await loading;

        expect(useStore.getState().hiddenTx!.map((t) => t.id)).toEqual([2]);
        expect(read).toHaveBeenCalledTimes(2);
    });

    it("logout clears the hidden list", () => {
        vi.stubGlobal("localStorage", { removeItem: () => {} });
        useStore.setState({ hiddenTx: [{ ...tx(9), hidden: true }] });

        useStore.getState().logout();

        expect(useStore.getState().hiddenTx).toBeNull();
        vi.unstubAllGlobals();
    });

    it("load clears hidden rows before replacing the snapshot", async () => {
        let resolveSnapshot: (value: Snapshot) => void;
        vi.spyOn(api, "snapshot").mockReturnValue(
            new Promise((resolve) => {
                resolveSnapshot = resolve;
            }),
        );
        vi.spyOn(api, "hiddenTx").mockResolvedValue({ total: 0, rows: [] });
        useStore.setState({ hiddenTx: [{ ...tx(9), hidden: true }] });

        const loading = useStore.getState().load();
        expect(useStore.getState().hiddenTx).toBeNull();

        resolveSnapshot!({ ...useStore.getState().snapshot!, transactionsTotal: 3 });
        await loading;
    });

    it("a failed hide patch surfaces a toast", async () => {
        vi.spyOn(api, "patchTx").mockRejectedValue(new Error("network down"));

        useStore.getState().hideTx(2);
        await vi.waitFor(() => expect(useStore.getState().toast).toBeTruthy());

        expect(useStore.getState().toast!.title).toMatch(/hide/i);
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        expect(useStore.getState().hiddenTx).toEqual([]);
    });

    it("rolls back a failed hide after hiding another transaction", async () => {
        let rejectFirst: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    rejectFirst = reject;
                }),
            )
            .mockResolvedValueOnce({});

        useStore.getState().hideTx(1);
        useStore.getState().hideTx(2);
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledTimes(2));
        rejectFirst!(new Error("network down"));

        await vi.waitFor(() =>
            expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]),
        );
        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([2]);
    });

    it("rolls back a failed unhide after unhiding another transaction", async () => {
        let rejectFirst: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    rejectFirst = reject;
                }),
            )
            .mockResolvedValueOnce({});
        useStore.setState({
            snapshot: buildSnapshot({
                transactions: [tx(3, "2026-02-01T00:00:00")],
                transactionsTotal: 1,
            }),
            hiddenTx: [
                { ...tx(1, "2026-01-01T00:00:00"), hidden: true },
                { ...tx(2), hidden: true },
            ],
        });

        useStore.getState().unhideTx(1);
        useStore.getState().unhideTx(2);
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledTimes(2));
        rejectFirst!(new Error("network down"));

        await vi.waitFor(() =>
            expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([2, 3]),
        );
        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([1]);
    });

    it("rolls back a failed hide when optional snapshot state is absent", async () => {
        let rejectHide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectHide = reject;
            }),
        );
        useStore.setState((state) => ({
            snapshot: withoutTransactionsTotal(state.snapshot!),
        }));

        useStore.getState().hideTx(1);
        useStore.setState((state) => ({
            snapshot: withoutTransactionsTotal(state.snapshot!),
            hiddenTx: null,
        }));
        rejectHide!(new Error("hide failed"));
        await vi.waitFor(() => expect(useStore.getState().toast?.title).toMatch(/hide/i));

        expect(useStore.getState().snapshot!.transactionsTotal).toBe(1);
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toContain(1);
        expect(useStore.getState().hiddenTx).toEqual([]);
    });

    it("rolls back a failed unhide when optional snapshot state is absent", async () => {
        let rejectUnhide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectUnhide = reject;
            }),
        );
        const hidden = { ...tx(1, "2026-01-01T00:00:00"), hidden: true };
        useStore.setState((state) => ({
            snapshot: withoutTransactionsTotal({
                ...state.snapshot!,
                transactions: state.snapshot!.transactions.filter((row) => row.id !== 1),
            }),
            hiddenTx: [hidden],
        }));

        useStore.getState().unhideTx(1);
        useStore.setState((state) => ({
            snapshot: withoutTransactionsTotal(state.snapshot!),
            hiddenTx: null,
        }));
        rejectUnhide!(new Error("unhide failed"));
        await vi.waitFor(() => expect(useStore.getState().toast?.title).toMatch(/unhide/i));

        expect(useStore.getState().snapshot!.transactionsTotal).toBe(0);
        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([1]);
    });

    it("does not roll back a failed hide after logout changes the session", async () => {
        let rejectHide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectHide = reject;
            }),
        );

        useStore.getState().hideTx(2);
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
        useStore.getState().logout();
        rejectHide!(new Error("old session"));
        await flush();

        expect(useStore.getState().snapshot).toBeNull();
        expect(useStore.getState().hiddenTx).toBeNull();
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back a failed hide after the token changes externally", async () => {
        let rejectHide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectHide = reject;
            }),
        );
        localStorage.setItem("monori_token", "user-a");

        useStore.getState().hideTx(2);
        localStorage.setItem("monori_token", "user-b");
        rejectHide!(new Error("old session"));
        await flush();

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back a failed hide over a replacement snapshot", async () => {
        let rejectHide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectHide = reject;
            }),
        );
        vi.spyOn(api, "snapshot").mockResolvedValue(
            buildSnapshot({ transactions: [tx(1), tx(3)], transactionsTotal: 2 }),
        );
        vi.spyOn(api, "hiddenTx").mockResolvedValue({ total: 0, rows: [] });

        useStore.getState().hideTx(2);
        await useStore.getState().load();
        rejectHide!(new Error("stale hide"));
        await flush();

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
        expect(useStore.getState().toast?.content).toBe("Error: stale hide");
    });

    it("does not roll back an old hide after a newer unhide of the same row", async () => {
        let rejectHide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    rejectHide = reject;
                }),
            )
            .mockResolvedValueOnce({});

        useStore.getState().hideTx(2);
        useStore.getState().unhideTx(2);
        rejectHide!(new Error("old hide"));
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledTimes(2));

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        expect(useStore.getState().hiddenTx).toEqual([]);
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back an old unhide after a newer hide of the same row", async () => {
        let rejectUnhide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx")
            .mockReturnValueOnce(
                new Promise((_, reject) => {
                    rejectUnhide = reject;
                }),
            )
            .mockResolvedValueOnce({});
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [tx(1), tx(3)], transactionsTotal: 2 }),
            hiddenTx: [{ ...tx(2), hidden: true }],
        });

        useStore.getState().unhideTx(2);
        useStore.getState().hideTx(2);
        rejectUnhide!(new Error("old unhide"));
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledTimes(2));

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 3]);
        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([2]);
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back a failed unhide after logout changes the session", async () => {
        let rejectUnhide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectUnhide = reject;
            }),
        );
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [tx(1), tx(3)], transactionsTotal: 2 }),
            hiddenTx: [{ ...tx(2), hidden: true }],
        });

        useStore.getState().unhideTx(2);
        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        useStore.getState().logout();
        rejectUnhide!(new Error("old session"));
        await flush();

        expect(useStore.getState().snapshot).toBeNull();
        expect(useStore.getState().hiddenTx).toBeNull();
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back a failed unhide after the token changes externally", async () => {
        let rejectUnhide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectUnhide = reject;
            }),
        );
        localStorage.setItem("monori_token", "user-a");
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [tx(1), tx(3)], transactionsTotal: 2 }),
            hiddenTx: [{ ...tx(2), hidden: true }],
        });

        useStore.getState().unhideTx(2);
        localStorage.setItem("monori_token", "user-b");
        rejectUnhide!(new Error("old session"));
        await flush();

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        expect(useStore.getState().toast).toBeNull();
    });

    it("does not roll back a failed unhide over a replacement snapshot", async () => {
        let rejectUnhide: (reason?: unknown) => void;
        vi.spyOn(api, "patchTx").mockReturnValue(
            new Promise((_, reject) => {
                rejectUnhide = reject;
            }),
        );
        vi.spyOn(api, "snapshot").mockResolvedValue(
            buildSnapshot({ transactions: [tx(1), tx(2), tx(3)], transactionsTotal: 3 }),
        );
        vi.spyOn(api, "hiddenTx").mockResolvedValue({ total: 0, rows: [] });
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [tx(1), tx(3)], transactionsTotal: 2 }),
            hiddenTx: [{ ...tx(2), hidden: true }],
        });

        useStore.getState().unhideTx(2);
        await useStore.getState().load();
        rejectUnhide!(new Error("stale unhide"));
        await flush();

        expect(useStore.getState().snapshot!.transactions.map((row) => row.id)).toEqual([1, 2, 3]);
        expect(useStore.getState().toast?.content).toBe("Error: stale unhide");
    });

    it("restarts an active fill only after a successful visibility change", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        const fill = vi.fn().mockResolvedValue(undefined);
        useStore.setState({
            fillTransactions: fill,
            txProgress: { loaded: 1, total: 3 },
        });

        useStore.getState().hideTx(2);
        await vi.waitFor(() => expect(fill).toHaveBeenCalledOnce());
        useStore.setState({ txProgress: null });
        useStore.getState().unhideTx(2);
        await flush();

        expect(fill).toHaveBeenCalledOnce();
    });

    it("does not restart an inactive fill for hide and restarts an active fill for unhide", async () => {
        vi.spyOn(api, "patchTx").mockResolvedValue({});
        const fill = vi.fn().mockResolvedValue(undefined);
        useStore.setState({ fillTransactions: fill, txProgress: null });

        useStore.getState().hideTx(2);
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledOnce());
        await flush();
        expect(fill).not.toHaveBeenCalled();

        useStore.setState({ txProgress: { loaded: 2, total: 3 } });
        useStore.getState().unhideTx(2);
        await vi.waitFor(() => expect(api.patchTx).toHaveBeenCalledTimes(2));
        await vi.waitFor(() => expect(fill).toHaveBeenCalledOnce());
    });

    it("restores failed unhide count and canonical hidden order", async () => {
        vi.spyOn(api, "patchTx").mockRejectedValue(new Error("network down"));
        useStore.setState({
            snapshot: buildSnapshot({ transactions: [tx(3)], transactionsTotal: 1 }),
            hiddenTx: [
                { ...tx(2, "2026-02-01T00:00:00"), hidden: true },
                { ...tx(1, "2026-01-01T00:00:00"), hidden: true },
            ],
        });

        useStore.getState().unhideTx(1);
        await vi.waitFor(() => expect(useStore.getState().toast?.title).toMatch(/unhide/i));

        expect(useStore.getState().snapshot!.transactionsTotal).toBe(1);
        expect(useStore.getState().hiddenTx!.map((row) => row.id)).toEqual([1, 2]);
    });
});
