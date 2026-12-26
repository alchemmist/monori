import { budgetFixture } from "./test/budgetView.js";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "./api.js";
import { sendWrite, watchChanges } from "./live.js";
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
    for (const [, init] of poll.mock.calls) expect(init?.priority).toBe("low");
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

it("waits for visibility and backs off on a rejected replacement without losing the change", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    const poll = vi
        .fn<typeof fetch>()
        .mockImplementation(async () => Response.json({ cursor: "b", refresh: true }));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(false);
    const stop = watchChanges("a", refresh);
    expect(poll).not.toHaveBeenCalled();
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(3000);
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(poll).toHaveBeenCalledTimes(1);
    stop();
});

it("stops polling when authorization expires", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", poll);
    const stop = watchChanges("a", refreshLive);
    await vi.advanceTimersByTimeAsync(5000);
    expect(poll).toHaveBeenCalledTimes(1);
    stop();
});

it("stops polling when the session is forbidden", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", poll);
    const stop = watchChanges("a", refreshLive);
    await vi.advanceTimersByTimeAsync(5000);
    expect(poll).toHaveBeenCalledTimes(1);
    stop();
});

it("uses the same tab for an early authorized write and the initial poll", async () => {
    localStorage.setItem("monori_token", "session");
    const poll = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", poll);
    await sendWrite("/api/groups", { method: "POST" }, { Authorization: "Bearer session" });
    const stop = watchChanges("a", refreshLive);
    const source = new Headers(poll.mock.calls[0]?.[1]?.headers).get("X-Monori-Tab");
    expect(source).toBeTruthy();
    expect(new Headers(poll.mock.calls[1]?.[1]?.headers).get("X-Monori-Tab")).toBe(source);
    stop();
});

it("restarts the initial hidden read, rejecting stale rows and clearing the load error", async () => {
    useStore.setState({
        snapshot: buildSnapshot(),
        loading: false,
        error: "offline",
        hiddenTx: null,
    });
    let resolve!: (value: Awaited<ReturnType<typeof api.hiddenTx>>) => void;
    const page = new Promise<Awaited<ReturnType<typeof api.hiddenTx>>>((done) => {
        resolve = done;
    });
    vi.spyOn(api, "hiddenTx").mockReturnValueOnce(page).mockResolvedValue({ total: 0, rows: [] });
    vi.spyOn(api, "snapshot").mockResolvedValue(buildSnapshot());
    const stale = useStore.getState().loadHiddenTx();
    await refreshLive(() => true);
    const fresh = useStore.getState().hiddenTx;
    resolve({ total: 0, rows: [] });
    await stale;
    expect(api.hiddenTx).toHaveBeenCalledTimes(2);
    expect(fresh).toEqual([]);
    expect(useStore.getState().hiddenTx).toBe(fresh);
    expect(useStore.getState().error).toBeNull();
});

it("reconciles an uncertain local write even if the server suppresses its echo", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: false }))
        .mockRejectedValueOnce(new Error("lost response"))
        .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("a", refresh);
    await expect(sendWrite("/api/groups", { method: "POST" }, {})).rejects.toThrow();
    await vi.advanceTimersByTimeAsync(500);
    expect(refresh).toHaveBeenCalledTimes(1);
    stop();
});

it("merges late creations into the current snapshot without duplicating live rows", async () => {
    useStore.setState({ snapshot: buildSnapshot() });
    vi.spyOn(api, "createGroup").mockResolvedValue({ id: 42 });
    const group = { name: "External", kind: "expense" as const };
    const pending = useStore.getState().createGroup(group);
    const fresh = buildSnapshot({ groups: [{ ...group, id: 42, sort: 1 }] });
    useStore.setState({ snapshot: fresh });
    await pending;
    expect(useStore.getState().snapshot).toBe(fresh);
});

it("waits a poll window on capacity errors and cancels backoff immediately", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 429 }));
    vi.stubGlobal("fetch", poll);
    const stop = watchChanges("a", refreshLive);
    await vi.advanceTimersByTimeAsync(19999);
    expect(poll).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(2);
    stop();
    expect(vi.getTimerCount()).toBe(0);
});

it("doubles a rejected replacement's retry then caps it at thirty seconds", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockImplementation(async () => Response.json({ cursor: "b", refresh: true }));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(false);
    const stop = watchChanges("a", refresh);
    await vi.advanceTimersByTimeAsync(200);
    expect(refresh).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(999);
    expect(refresh).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1999);
    expect(refresh).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(3999);
    expect(refresh).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(7999);
    expect(refresh).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(15999);
    expect(refresh).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledTimes(6);
    stop();
});

it("refreshes only the budget view when another tab edits its ledger", async () => {
    useStore.setState({ snapshot: budgetFixture(), loading: false, txProgress: null });
    const updated = budgetFixture();
    const read = vi.spyOn(api, "snapshot").mockResolvedValue(updated);
    expect(await refreshLive(() => true)).toBe(true);
    expect(read).toHaveBeenCalledWith({ budgetFloor: 2020 });
    expect(useStore.getState().snapshot).toBe(updated);
});

it("doubles a rejected poll then caps its retry at thirty seconds", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi.fn<typeof fetch>().mockRejectedValue(new Error("offline"));
    vi.stubGlobal("fetch", poll);
    const stop = watchChanges("a", refreshLive);
    expect(poll).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(999);
    expect(poll).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1999);
    expect(poll).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(3999);
    expect(poll).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(7999);
    expect(poll).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(15999);
    expect(poll).toHaveBeenCalledTimes(5);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(6);
    await vi.advanceTimersByTimeAsync(29999);
    expect(poll).toHaveBeenCalledTimes(6);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll).toHaveBeenCalledTimes(7);
    stop();
});
