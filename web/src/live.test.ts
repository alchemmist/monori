import { afterEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { watchChanges } from "./live.js";
import { refreshLive, useStore } from "./store.js";
import { buildSnapshot } from "./test/render.js";

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
    localStorage.removeItem("monori_token");
});

it("advances past an echo, retries a lost connection and applies one external snapshot", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: false }))
        .mockRejectedValueOnce(new Error("offline"))
        .mockResolvedValueOnce(Response.json({ cursor: "c", refresh: true }))
        .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", poll);
    const snapshot = buildSnapshot();
    useStore.setState({ snapshot: buildSnapshot(), loading: false, txProgress: null });
    const load = vi.spyOn(api, "snapshot").mockResolvedValue(snapshot);
    const stop = watchChanges("a", refreshLive);
    await vi.advanceTimersByTimeAsync(1500);
    expect(poll.mock.calls.map(([url]) => url)).toEqual(
        ["a", "b", "b", "c"].map((c) => `/api/changes?since=${c}`),
    );
    expect(load).toHaveBeenCalledTimes(1);
    expect(useStore.getState().snapshot).toBe(snapshot);
    stop();
    expect(poll.mock.calls[3]?.[1]?.signal?.aborted).toBe(true);
});

it("discards refreshes racing edits or logout", async () => {
    const edited = buildSnapshot();
    useStore.setState({ snapshot: buildSnapshot(), loading: false, txProgress: null });
    vi.spyOn(api, "snapshot").mockResolvedValue(buildSnapshot());
    const pending = refreshLive(() => true);
    useStore.setState({ snapshot: edited });
    expect(await pending).toBe(false);
    expect(await refreshLive(() => false)).toBe(false);
    expect(useStore.getState().snapshot).toBe(edited);
});
