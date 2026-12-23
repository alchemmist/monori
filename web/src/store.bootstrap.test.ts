import { beforeEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import * as kernel from "./engine/kernel.js";
import { useStore, refreshLive } from "./store.js";
import { budgetBootstrapFixture } from "./test/budgetView.js";
import { resetStore, setPath } from "./test/render.js";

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

it("retains the light ledger request for routes without a budget floor", async () => {
    const snapshot = { ...budgetBootstrapFixture().budgetView!.original, transactionsTotal: 0 };
    vi.spyOn(kernel, "ensureKernelReady").mockResolvedValue();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(snapshot);
    expect(await useStore.getState().load()).toBeNull();
    expect(fetch).toHaveBeenCalledWith({ light: true });
    expect(useStore.getState().kernelPending).toBe(false);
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
