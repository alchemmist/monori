import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { TabDescriptor } from "./types.js";

/**
 * The restored-tabs seeding runs once, at store module load, so each case here
 * imports a fresh store module against its own stubbed persistence layer.
 */
async function storeWith(restored: TabDescriptor[]) {
    vi.resetModules();
    vi.doMock("./ui/tabPersist.js", () => ({
        loadTabs: () => restored,
        saveTabs: () => {},
    }));
    const { useStore } = await import("./store.js");
    return useStore;
}

afterEach(() => {
    vi.doUnmock("./ui/tabPersist.js");
    vi.resetModules();
});

it("starts without a pending kernel before the first load", async () => {
    const useStore = await storeWith([]);
    expect(useStore.getState().kernelPending).toBe(false);
    expect(useStore.getState().snapshot).toBeNull();
});

describe("tab ids across a reload", () => {
    it("adopts the restored tabs as the starting state", async () => {
        const restored = [{ id: 4, key: "a", kind: "note", props: {} }];
        const useStore = await storeWith(restored);
        expect(useStore.getState().tabs).toEqual(restored);
    });

    it("caps restored tabs and rejects additions without evicting open work", async () => {
        const restored = Array.from({ length: 8 }, (_, id) => ({
            id,
            key: `note-${id}`,
            kind: "note",
            props: {},
        }));
        const store = await storeWith(restored);
        const state = store.getState();
        expect(state.tabs).toEqual(restored.slice(0, 7));
        state.openTab("note");
        expect(store.getState().tabs).toEqual(state.tabs);
        expect(store.getState().toast?.title).toBe("Tab limit reached");
        state.closeTab(0);
        state.openSplitTabs([10, 11]);
        expect(store.getState().tabs).toHaveLength(6);
        state.openSplitTabs([10]);
        expect(store.getState().tabs).toHaveLength(7);
    });

    it("issues ids past the highest restored one, not past the last one", async () => {
        // the highest id sits in the middle: a reducer that tracked the minimum
        // or the last element would reissue 8 and collide
        const useStore = await storeWith([
            { id: 3, key: "a", kind: "note", props: {} },
            { id: 8, key: "b", kind: "note", props: {} },
            { id: 5, key: "c", kind: "note", props: {} },
        ]);

        useStore.getState().openTab("note", {}, "new");

        expect(useStore.getState().tabs.at(-1)!.id).toBe(9);
    });

    it("starts at one when nothing came back from storage", async () => {
        const useStore = await storeWith([]);
        useStore.getState().openTab("note", {}, "new");
        expect(useStore.getState().tabs).toEqual([{ id: 1, key: "new", kind: "note", props: {} }]);
    });
});

it("exposes the reporting-currency hook after restoring the store", async () => {
    const store = await storeWith([]);
    store.setState({ user: { id: 1, email: "u@example.com", baseCurrency: "USD" } });
    const { useBaseCurrency } = await import("./store.js");
    const { result } = renderHook(() => useBaseCurrency());
    expect(result.current).toBe("USD");
    act(() => store.setState({ user: { id: 1, email: "u@example.com", baseCurrency: "EUR" } }));
    expect(result.current).toBe("EUR");
});
