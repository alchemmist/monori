import { useStore } from "../../store.js";
import { renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Ledger } from "../../../mfk/mfk_wasm.js";
import { nativeSnapshots } from "../../engine/ledger.js";
import { resetStore, seed } from "../../test/render.jsx";
import { useTransactionControls } from "./useTransactionControls.js";
import { useTransactionQuery } from "./useTransactionQuery.js";

it.each([
    { bounds: [], latest: undefined },
    { bounds: ["2026-03-01T22:30:00"], latest: "2026-03-01" },
    { bounds: ["2025-12-01", "2026-03-02T18:00:00"], latest: "2026-03-02" },
])("reads the last calendar date from native bounds $bounds", ({ bounds, latest }) => {
    resetStore();
    const snapshot = seed({ transactions: [] });
    const ledger = new Ledger(snapshot.transactions);
    vi.spyOn(ledger, "bounds").mockReturnValue(bounds);
    nativeSnapshots.set(useStore.getState().snapshot!, ledger);
    const { result } = renderHook(() => useTransactionQuery(useTransactionControls()));
    expect(result.current.metadata.latestDate).toBe(latest);
});
