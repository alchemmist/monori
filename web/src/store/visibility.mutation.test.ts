import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { refreshLive, useStore } from "../store.js";
import { buildSnapshot, resetStore, seed, setPath, tx } from "../test/render.js";

const state = useStore.getState;
const hidden = tx(4, { hidden: true });
beforeEach(() => {
    resetStore();
    setPath("/transactions");
    seed({ transactions: [tx(1)] });
    vi.spyOn(api, "snapshot").mockResolvedValue(buildSnapshot());
});
afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it("stops at an empty hidden page even if the advertised total is larger", async () => {
    const read = vi
        .spyOn(api, "hiddenTx")
        .mockResolvedValueOnce({ rows: [hidden], total: 3 })
        .mockResolvedValueOnce({ rows: [], total: 3 })
        .mockRejectedValue(new Error("repeated empty page"));
    await state().loadHiddenTx();
    expect(read.mock.calls).toEqual([[0], [1]]);
    expect(state().hiddenTx).toEqual([hidden]);
    expect(state().toast).toBeNull();
    state().unhideTx(99);
    expect(state().hiddenTx).toEqual([hidden]);
    expect(state().snapshot?.transactions).toEqual([tx(1)]);
});

it("does not retry a completed hidden read failure on live refresh", async () => {
    const read = vi.spyOn(api, "hiddenTx").mockRejectedValue(new Error("offline"));
    await state().loadHiddenTx();
    expect(state().toast?.content).toBe("Error: offline");
    await expect(refreshLive(() => true)).resolves.toBe(true);
    expect(read).toHaveBeenCalledOnce();
    expect(state().hiddenTx).toBeNull();
});

it("refreshes a pending hidden read even if an older request finished", async () => {
    let release!: () => void;
    const read = vi
        .spyOn(api, "hiddenTx")
        .mockResolvedValueOnce({ rows: [], total: 0 })
        .mockReturnValueOnce(
            new Promise((resolve) => {
                release = () => resolve({ rows: [], total: 0 });
            }),
        )
        .mockResolvedValue({ rows: [hidden], total: 1 });
    const older = state().loadHiddenTx();
    const pending = state().loadHiddenTx();
    await older;
    await expect(refreshLive(() => true)).resolves.toBe(true);
    release();
    await pending;
    expect(read).toHaveBeenCalledTimes(3);
    expect(state().hiddenTx).toEqual([hidden]);
});

it("does not carry an optimistic hide into a fresh store", async () => {
    let release!: () => void;
    vi.spyOn(api, "patchTx").mockReturnValueOnce(
        new Promise((resolve) => {
            release = () => resolve({});
        }),
    );
    state().hideTx(1);
    expect(state().hiddenTx).toEqual([tx(1, { hidden: true })]);
    resetStore();
    seed({ transactions: [tx(1, { amount: -350 })] });
    vi.spyOn(api, "hiddenTx").mockResolvedValue({ rows: [], total: 0 });
    await state().loadHiddenTx();
    expect(state().hiddenTx).toEqual([]);
    release();
    await state().loadHiddenTx();
    expect(state().snapshot?.transactions).toEqual([tx(1, { amount: -350 })]);
});
