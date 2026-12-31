import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import * as kernel from "./engine/kernel.js";
import { useStore, refreshLive } from "./store.js";
import { budgetFixture, budgetBootstrapFixture } from "./test/budgetView.js";
import { resetStore, setPath, buildSnapshot, tx } from "./test/render.js";

beforeEach(() => {
    resetStore();
    setPath("/budget");
    localStorage.clear();
});

function stalledKernel() {
    let resume!: () => void;
    let fail!: (reason: Error) => void;
    vi.spyOn(kernel, "ensureKernelReady").mockReturnValue(
        new Promise<void>((resolve, reject) => {
            resume = resolve;
            fail = reject;
        }),
    );
    return { resume, fail };
}

it("publishes a read-only table before WASM and starts warming only after readiness", async () => {
    const view = budgetBootstrapFixture();
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(view);
    expect(useStore.getState().kernelPending).toBe(false);
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await vi.waitFor(() => expect(useStore.getState().snapshot).toBe(view));
    expect(useStore.getState().kernelPending).toBe(true);
    expect(useStore.getState().loading).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(1);
    gate.resume();
    expect(await opening).toBeNull();
    expect(useStore.getState().kernelPending).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
});

it("finishes an already published bootstrap after a transfer deletion", async () => {
    const view = budgetBootstrapFixture();
    const gate = stalledKernel();
    vi.spyOn(api, "snapshot").mockResolvedValue({ ...view, transactionsTotal: 3 });
    vi.spyOn(api, "deleteTransferWithLegs").mockResolvedValue({ deleted: 2 });
    const opening = useStore.getState().load({ budgetFloor: 2020 });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    await useStore.getState().deleteTransferWithLegs("pair");
    gate.resume();
    await expect(opening).resolves.toBeNull();
    expect(useStore.getState().kernelPending).toBe(false);
    expect(useStore.getState().snapshot?.transactionsTotal).toBe(1);
});

it("reports failed initialization and can retry the same compact view", async () => {
    const view = budgetBootstrapFixture();
    const gate = stalledKernel();
    vi.spyOn(api, "snapshot").mockResolvedValue(view);
    const opening = useStore.getState().load({ budgetFloor: 2020 });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    gate.fail(new Error("kernel offline"));
    expect(await opening).toContain("kernel offline");
    expect(useStore.getState().error).toContain("kernel offline");
    expect(useStore.getState().kernelPending).toBe(false);
    vi.mocked(kernel.ensureKernelReady).mockResolvedValue();
    expect(await useStore.getState().load({ budgetFloor: 2020 })).toBeNull();
    expect(useStore.getState().error).toBeNull();
});

it("enables the latest live projection when startup completes without warming the old one", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(updated);
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    expect(await refreshLive(() => true)).toBe(true);
    expect(useStore.getState().snapshot).toBe(updated);
    gate.resume();
    expect(await opening).toBeNull();
    expect(useStore.getState().kernelPending).toBe(false);
    expect(useStore.getState().snapshot).toBe(updated);
    expect(fetch).toHaveBeenCalledTimes(2);
});

it("reports a bootstrap kernel failure after live refresh replaces the fill generation", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(updated);
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    expect(await refreshLive(() => true)).toBe(true);
    gate.fail(new Error("kernel offline"));
    expect(await opening).toContain("kernel offline");
    expect(useStore.getState()).toMatchObject({
        error: "Error: kernel offline",
        loading: false,
        kernelPending: false,
    });
    expect(useStore.getState().snapshot).toBe(updated);
    expect(fetch).toHaveBeenCalledTimes(2);
});

it("does not clear a kernel failure through live refresh until a retry succeeds", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    const gate = stalledKernel();
    vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(updated);
    const opening = useStore.getState().load({ budgetFloor: 2020 });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    gate.fail(new Error("kernel offline"));
    await opening;
    await expect(refreshLive(() => true)).rejects.toThrow("kernel offline");
    expect(useStore.getState()).toMatchObject({
        error: "Error: kernel offline",
        kernelPending: false,
    });
    expect(useStore.getState().snapshot).toBe(view);
    vi.mocked(kernel.ensureKernelReady).mockResolvedValue();
    expect(await refreshLive(() => true)).toBe(true);
    expect(useStore.getState()).toMatchObject({ error: null, kernelPending: false });
    expect(useStore.getState().snapshot).toBe(updated);
});

it("rechecks kernel readiness after initialization fails during a live snapshot fetch", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    const gate = stalledKernel();
    let reply!: () => void;
    vi.spyOn(api, "snapshot")
        .mockResolvedValueOnce(view)
        .mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    reply = () => resolve(updated);
                }),
        );
    const opening = useStore.getState().load({ budgetFloor: 2020 });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    const refreshing = refreshLive(() => true);
    gate.fail(new Error("kernel offline"));
    await opening;
    const retry = stalledKernel();
    reply();
    await vi.waitFor(() => expect(kernel.ensureKernelReady).toHaveBeenCalledTimes(2));
    expect(useStore.getState().error).toBe("Error: kernel offline");
    expect(useStore.getState().snapshot).toBe(view);
    retry.resume();
    expect(await refreshing).toBe(true);
    expect(useStore.getState()).toMatchObject({ error: null, kernelPending: false });
    expect(useStore.getState().snapshot).toBe(updated);
});

it.each(["request", "session"])(
    "does not publish a stale bootstrap failure after a new %s",
    async (reason) => {
        const view = budgetBootstrapFixture();
        const updated = budgetBootstrapFixture();
        const gate = stalledKernel();
        vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(updated);
        const opening = useStore.getState().load({ budgetFloor: 2020 });
        await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
        if (reason === "request") {
            vi.mocked(kernel.ensureKernelReady).mockResolvedValue();
            await useStore.getState().load({ budgetFloor: 2020 });
        } else localStorage.setItem("monori_token", "next-session");
        gate.fail(new Error("old kernel failure"));
        await opening;
        expect(useStore.getState().error).toBeNull();
        expect(useStore.getState().snapshot).toBe(reason === "request" ? updated : view);
        expect(useStore.getState().kernelPending).toBe(reason === "session");
    },
);

it.each(["logout", "snapshot", "callback"])(
    "discards live refresh after %s changes during kernel retry",
    async (reason) => {
        const view = budgetBootstrapFixture();
        const updated = budgetBootstrapFixture();
        const replacement = budgetBootstrapFixture();
        const gate = stalledKernel();
        vi.spyOn(api, "snapshot").mockResolvedValue(updated);
        useStore.setState({
            snapshot: view,
            loading: false,
            error: "Error: kernel offline",
            kernelPending: false,
        });
        let current = true;
        const refreshing = refreshLive(() => current);
        await vi.waitFor(() => expect(kernel.ensureKernelReady).toHaveBeenCalledTimes(1));
        if (reason === "logout") useStore.getState().logout();
        else if (reason === "snapshot") useStore.setState({ snapshot: replacement });
        else current = false;
        gate.resume();
        expect(await refreshing).toBe(false);
        expect(useStore.getState().snapshot).toBe(
            reason === "logout" ? null : reason === "snapshot" ? replacement : view,
        );
        expect(useStore.getState().error).toBe("Error: kernel offline");
    },
);

it("discards live refresh superseded by a load before that load replaces the snapshot", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    const replacement = budgetBootstrapFixture();
    const gate = stalledKernel();
    let reply!: () => void;
    const fetch = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(updated)
        .mockImplementationOnce(
            () =>
                new Promise((resolve) => {
                    reply = () => resolve(replacement);
                }),
        );
    useStore.setState({ snapshot: view, loading: false, error: "Error: kernel offline" });
    const refreshing = refreshLive(() => true);
    await vi.waitFor(() => expect(kernel.ensureKernelReady).toHaveBeenCalledTimes(1));
    const opening = useStore.getState().load({ budgetFloor: 2020 });
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    gate.resume();
    expect(await refreshing).toBe(false);
    expect(useStore.getState().snapshot).toBe(view);
    reply();
    expect(await opening).toBeNull();
    expect(useStore.getState().snapshot).toBe(replacement);
});

it.each(["pending kernel", "settled first load"])(
    "preserves the replacement load when live refresh arrives with a %s",
    async (stage) => {
        const view = budgetBootstrapFixture();
        const ledger = { ...view.budgetView!.original, transactionsTotal: 0 };
        const gate = stalledKernel();
        let reply!: () => void;
        const fetch = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(view)
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        reply = () => resolve(ledger);
                    }),
            )
            .mockResolvedValue(budgetBootstrapFixture());
        const first = useStore.getState().load({ budgetFloor: 2020 });
        await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
        const replacement = useStore.getState().load({ ledgerEntry: true });
        await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
        if (stage === "settled first load") {
            gate.resume();
            await first;
        }
        const refreshed = await refreshLive(() => true);
        gate.resume();
        reply();
        await first;
        const result = await replacement;
        expect(useStore.getState().kernelPending).toBe(false);
        expect(useStore.getState().snapshot).toBe(ledger);
        expect(result).toBeNull();
        expect(refreshed).toBe(false);
        expect(fetch).toHaveBeenCalledTimes(2);
    },
);

it("permits live recovery after the replacement snapshot fails", async () => {
    const view = budgetBootstrapFixture();
    const updated = budgetBootstrapFixture();
    vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    vi.spyOn(api, "snapshot")
        .mockRejectedValueOnce(new Error("snapshot offline"))
        .mockResolvedValue(updated);
    useStore.setState({ snapshot: view, loading: false });
    expect(await useStore.getState().load({ ledgerEntry: true })).toContain("snapshot offline");
    expect(await refreshLive(() => true)).toBe(true);
    expect(useStore.getState().snapshot).toBe(updated);
    expect(useStore.getState().error).toBeNull();
});

it("clears the pending flag when the snapshot fails before a bootstrap can be published", async () => {
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockRejectedValue(new Error("snapshot offline"));
    expect(await useStore.getState().load({ budgetFloor: 2020, prefetch: true })).toContain(
        "snapshot offline",
    );
    expect(useStore.getState().kernelPending).toBe(false);
    expect(useStore.getState().loading).toBe(false);
    gate.resume();
    expect(fetch).toHaveBeenCalledTimes(1);
});

it("does not start a kernel retry for a live snapshot received after logout", async () => {
    const view = budgetBootstrapFixture();
    const ready = vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    let reply!: () => void;
    vi.spyOn(api, "snapshot").mockImplementation(
        () =>
            new Promise((resolve) => {
                reply = () => resolve(budgetBootstrapFixture());
            }),
    );
    useStore.setState({ snapshot: view, loading: false, error: "Error: kernel offline" });
    const refreshing = refreshLive(() => true);
    useStore.getState().logout();
    reply();
    expect(await refreshing).toBe(false);
    expect(ready).not.toHaveBeenCalled();
    expect(useStore.getState().snapshot).toBeNull();
});

it("retains the light ledger request for routes without a budget floor", async () => {
    const snapshot = { ...budgetBootstrapFixture().budgetView!.original, transactionsTotal: 0 };
    vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(snapshot);
    expect(await useStore.getState().load()).toBeNull();
    expect(fetch).toHaveBeenCalledWith({ light: true });
    expect(useStore.getState().kernelPending).toBe(false);
});

it.each(["superseded", "left"])("discards demo startup when it is %s", async (reason) => {
    setPath("/demo/budget");
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(buildSnapshot());
    const first = useStore.getState().load();
    const next = reason === "superseded" ? useStore.getState().load() : undefined;
    if (reason === "left") setPath("/login");
    gate.resume();
    await first;
    if (next) await next;
    expect(fetch).toHaveBeenCalledTimes(reason === "superseded" ? 2 : 1);
    if (reason === "left") expect(useStore.getState().snapshot).toBeNull();
});

it.each(["budget", "session"])(
    "does not reuse ledger warming across a new %s request",
    async (reason) => {
        localStorage.setItem("monori_token", "first");
        vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
        const view = budgetFixture();
        const ledger = { ...view.budgetView!.original, transactions: [tx(1)] };
        const updated = reason === "budget" ? budgetFixture() : { ...ledger };
        const fetch = vi
            .spyOn(api, "snapshot")
            .mockResolvedValueOnce(view)
            .mockResolvedValueOnce(ledger)
            .mockResolvedValue(updated);
        await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
        if (reason === "session") localStorage.setItem("monori_token", "second");
        await useStore.getState().load(reason === "budget" ? { budgetFloor: 2020 } : {});
        expect(fetch).toHaveBeenCalledTimes(3);
        expect(useStore.getState().snapshot).toBe(updated);
    },
);

it("does not warm a budget superseded synchronously during its publication", async () => {
    vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    const view = budgetFixture();
    const updated = budgetFixture();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValueOnce(view).mockResolvedValue(updated);
    vi.spyOn(api, "transactions").mockResolvedValue({ rows: [], total: 0 });
    let next: Promise<string | null> | undefined;
    let replaced = false;
    const unsubscribe = useStore.subscribe((state) => {
        if (state.snapshot === view && !replaced) {
            replaced = true;
            next = state.load({ budgetFloor: 2020, preserveView: true });
        }
    });
    try {
        await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
        await next;
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(useStore.getState().snapshot).toBe(updated);
    } finally {
        unsubscribe();
    }
});

it("does not issue a fallback read when a failed warm read belongs to a superseded load", async () => {
    vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    const view = budgetFixture();
    const updated = budgetFixture();
    let fail!: (reason: Error) => void;
    const fetch = vi
        .spyOn(api, "snapshot")
        .mockResolvedValueOnce(view)
        .mockImplementationOnce(
            () =>
                new Promise((_, reject) => {
                    fail = reject;
                }),
        )
        .mockResolvedValue(updated);
    await useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    const old = useStore.getState().load();
    await Promise.resolve();
    await useStore.getState().load({ budgetFloor: 2020 });
    fail(new Error("warm read offline"));
    expect(await old).toContain("changed");
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(useStore.getState().snapshot).toBe(updated);
});

it.each(["session", "superseded"])("does not activate a stale %s table", async (reason) => {
    const view = budgetBootstrapFixture();
    const gate = stalledKernel();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(view);
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await vi.waitFor(() => expect(useStore.getState().kernelPending).toBe(true));
    let next: Promise<string | null> | undefined;
    if (reason === "session") localStorage.setItem("monori_token", "other-user");
    if (reason === "superseded") {
        fetch.mockResolvedValue(budgetBootstrapFixture());
        next = useStore.getState().load({ budgetFloor: 2020 });
        await vi.waitFor(() => expect(useStore.getState().snapshot).not.toBe(view));
    }
    gate.resume();
    expect(await opening).toContain("changed");
    if (next) expect(await next).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(reason === "superseded" ? 2 : 1);
});
