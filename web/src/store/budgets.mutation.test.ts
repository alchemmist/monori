import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { buildSnapshot, resetStore, seed, setPath } from "../test/render.js";

const state = useStore.getState;
const source = { year: 2026, categoryId: 2, month: 3, amount: 5600 };
const target = { ...source, year: 2027 };

beforeEach(() => {
    resetStore();
    setPath("/budget");
    seed({ budgets: [source, { ...target, amount: 3100 }] });
    vi.spyOn(api, "copyBudgetYear").mockResolvedValue({ copied: 1, budgets: [target] });
});
afterEach(() => {
    vi.restoreAllMocks();
    setPath("/");
});

it("uses the copied baseline only for later edits in the destination year", async () => {
    const put = vi.spyOn(api, "putBudget").mockRejectedValue(new Error("conflict"));
    const copy = state().copyBudgetYear(2026, 2027);
    const edits = [state().setBudget(2, 2027, 3, 9000), state().setBudget(2, 2026, 3, 0)];
    expect(state().snapshot?.budgets).toEqual([{ ...target, amount: 9000 }]);
    await expect(copy).resolves.toBe(1);
    for (const edit of edits) await expect(edit).rejects.toThrow("conflict");
    expect(put.mock.calls).toEqual([
        [{ ...target, amount: 9000, expectedAmount: 5600 }],
        [{ ...source, amount: 0, expectedAmount: 5600 }],
    ]);
    expect(state().snapshot?.budgets).toEqual([target, source]);
});

it("does not pin a previously edited cell to a stale baseline across copy and reload", async () => {
    const put = vi
        .spyOn(api, "putBudget")
        .mockResolvedValueOnce({})
        .mockRejectedValueOnce(new Error("conflict"));
    await state().setBudget(2, 2027, 3, 2900);
    await state().copyBudgetYear(2026, 2027);
    expect(state().snapshot?.budgets).toEqual([source, target]);
    const refreshed = { ...target, amount: 7500 };
    vi.spyOn(api, "snapshot").mockResolvedValue(buildSnapshot({ budgets: [source, refreshed] }));
    await state().load();
    await expect(state().setBudget(2, 2027, 3, 8000)).rejects.toThrow("conflict");
    expect(put).toHaveBeenLastCalledWith({ ...target, amount: 8000, expectedAmount: 7500 });
    expect(state().snapshot?.budgets).toEqual([source, refreshed]);
});
