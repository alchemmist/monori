import { expect, it, vi } from "vitest";
import * as binding from "../mfk/mfk_wasm.js";
import { api } from "./api.js";
import { ensureKernelReady } from "./engine/kernel.js";
import { useStore } from "./store.js";
import { budgetFixture } from "./test/budgetView.js";
import { durations } from "./loadTrace.js";

it("shares kernel startup with the budget fetch, keeps failed loads private and retries", async () => {
    const view = budgetFixture();
    const fetch = vi.spyOn(api, "snapshot").mockResolvedValue(view);
    let reject!: (reason: Error) => void;
    const init = vi.spyOn(binding, "default").mockImplementationOnce(
        () =>
            new Promise((_, fail) => {
                reject = fail;
            }),
    );
    const startup = ensureKernelReady();
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(ensureKernelReady()).toBe(startup);
    expect(init).toHaveBeenCalledTimes(1);
    reject(new Error("kernel offline"));
    expect(await opening).toContain("kernel offline");
    expect(useStore.getState().snapshot).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
    const clock = vi.spyOn(performance, "now").mockReturnValue(200);
    const retry = useStore.getState().load({ budgetFloor: 2020 });
    clock.mockReturnValue(237);
    expect(await retry).toBeNull();
    expect(durations.wasm).toBe(37);
    clock.mockRestore();
    expect(init).toHaveBeenCalledTimes(2);
    expect(useStore.getState().snapshot).toBe(view);
});

it("discards a budget if another tab changes accounts before the response", async () => {
    localStorage.setItem("monori_token", "first");
    let finish!: () => void;
    const fetch = vi.spyOn(api, "snapshot").mockImplementation(
        () =>
            new Promise((resolve) => {
                finish = () => resolve(budgetFixture());
            }),
    );
    fetch.mockClear();
    useStore.setState({ snapshot: null, loading: true, error: null });
    const opening = useStore.getState().load({ budgetFloor: 2020, prefetch: true });
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    localStorage.setItem("monori_token", "second");
    finish();
    const error = await opening;
    expect(error).toContain("Session changed");
    expect(useStore.getState()).toMatchObject({ snapshot: null, loading: false, error });
    expect(fetch).toHaveBeenCalledTimes(1);
});
