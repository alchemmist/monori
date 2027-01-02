import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { resetStore, seed, setPath } from "../test/render.js";

const state = useStore.getState;
const snapshot = () => state().snapshot!;

beforeEach(() => {
    resetStore();
    setPath("/demo");
    seed({ groups: [{ id: 1 }, { id: 2, kind: "goal" }, { id: 3 }] });
});
afterEach(() => {
    setPath("/");
    vi.restoreAllMocks();
});

it("retains catalog entries already received while their create requests were in flight", async () => {
    setPath("/app");
    vi.spyOn(api, "createGroup").mockResolvedValue({ id: 12 });
    vi.spyOn(api, "createCategory").mockResolvedValue({ id: 13 });
    vi.spyOn(api, "createAccount").mockResolvedValue({ id: 14 });
    const group = state().createGroup({ name: "Bills", kind: "expense" });
    const category = state().createCategory({ name: "Gas", groupId: 1 });
    const account = state().createAccount({ name: "Bank" });
    const latest = seed({
        groups: [{ id: 1 }, { id: 12, name: "Utilities" }],
        categories: [{ id: 2 }, { id: 13, name: "Heating" }],
        accounts: [{ id: 1 }, { id: 14, openingBalance: 2700 }],
    });
    await expect(Promise.all([group, category, account])).resolves.toEqual([12, 13, 14]);
    expect(snapshot().groups).toEqual(latest.groups);
    expect(snapshot().categories).toEqual(latest.categories);
    expect(snapshot().accounts).toEqual(latest.accounts);
});

it("rejects catalog creations from a logged out session", async () => {
    setPath("/app");
    vi.spyOn(api, "createGroup").mockResolvedValue({ id: 12 });
    vi.spyOn(api, "createCategory").mockResolvedValue({ id: 13 });
    vi.spyOn(api, "createAccount").mockResolvedValue({ id: 14 });
    const results = [
        state().createGroup({ name: "Bills", kind: "expense" }),
        state().createCategory({ name: "Gas", groupId: 1 }),
        state().createAccount({ name: "Bank" }),
    ];
    state().logout();
    seed();
    const fresh = snapshot();
    for (const result of results) await expect(result).rejects.toThrow("session changed");
    expect(snapshot()).toBe(fresh);
});

it("creates dated and open-ended goals and preserves goal edits across goal groups", async () => {
    await state().createCategory({ name: "Food", groupId: 1 });
    expect(snapshot().categories.at(-1)).not.toHaveProperty("goalStatus");
    const groupId = await state().createGroup({ name: "Next year", kind: "goal" });
    const date = "2027-01-31";
    await state().createCategory({
        groupId,
        name: "Travel",
        goalTarget: 40000,
        goalTargetDate: date,
    });
    const id = await state().createCategory({ groupId, name: "Fund", goalTarget: 90000 });
    expect(snapshot().categories.slice(-2)).toMatchObject([
        { goalTarget: 40000, goalTargetDate: date, goalStatus: "active" },
        { goalTarget: 90000, goalTargetDate: null, goalStatus: "active" },
    ]);
    const update = { goalTarget: 85000, goalTargetDate: date, goalStatus: "paused" };
    await state().patchCategory(id, update);
    await state().patchCategory(id, { groupId: 2 });
    await state().patchCategory(id, { name: "Reserve" });
    expect(snapshot().categories.at(-1)).toMatchObject({ ...update, groupId: 2, name: "Reserve" });
});

it("clears any remaining goal metadata on expense moves without adding it to ordinary categories", async () => {
    seed({
        groups: [{ id: 2, kind: "goal" }, { id: 3 }],
        categories: [
            { goalTarget: 5000 },
            { goalTargetDate: "2027-06-01" },
            { goalStatus: "active" },
            {},
        ],
    });
    for (const id of [1, 2, 3, 4]) await state().patchCategory(id, { groupId: 3 });
    for (const category of snapshot().categories.slice(0, 3)) {
        expect(category).toMatchObject({
            groupId: 3,
            goalTarget: null,
            goalTargetDate: null,
            goalStatus: null,
        });
    }
    expect(snapshot().categories[3]).not.toHaveProperty("goalTarget");
});

it("keeps unranked groups unranked when reordering a subset", async () => {
    const extra = { id: 8, name: "Unranked", kind: "expense" };
    useStore.setState({ snapshot: { ...snapshot(), groups: [...snapshot().groups, extra] } });
    await state().reorderGroups([2, 1]);
    expect(snapshot().groups.map((group) => group.sort)).toEqual([2, 1, 3, undefined]);
    expect(snapshot().groups.at(-1)).toStrictEqual(extra);
});

it("rejects a category move confirmed after logout", async () => {
    setPath("/app");
    vi.spyOn(api, "reorderCategories").mockImplementation(async () => {
        state().logout();
        return {};
    });
    await expect(state().moveCategory(2, 2, [1, 3, 2])).rejects.toThrow("session changed");
    expect(state().snapshot).toBeNull();
    expect(state().toast).toBeNull();
});
