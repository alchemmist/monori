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

// Measures the delay between consecutive retry attempts by recording the fake
// clock timestamp of each new attempt after jumping straight to the next
// scheduled timer, so the assertions observe the backoff schedule without
// pinning the initial delay, cumulative timer offsets, or ticking 1 ms at a
// time across hundreds of thousands of iterations. The loop observes until
// two consecutive gaps hit the thirty second cap, where the schedule stops
// doubling, and the bounded step count fails fast if retries stall first.
const cap = 30000;

async function retryGaps(attempt: () => number) {
    const stamps: number[] = [];
    const base = attempt();
    for (let steps = 0; steps < 40; steps++) {
        await vi.advanceTimersToNextTimerAsync();
        const seen = attempt();
        while (stamps.length < seen - base) stamps.push(Date.now());
        const gaps = stamps.slice(1).map((t, i) => t - stamps[i]!);
        if (gaps.at(-1) === cap && gaps.at(-2) === cap) return gaps;
    }
    throw new Error("retry sequence never reached two consecutive caps");
}

function expectDoublingBackoff(gaps: number[]) {
    expect(gaps.length).toBeGreaterThan(2);
    expect(gaps[0]).toBeGreaterThan(0);
    for (let i = 1; i < gaps.length; i++) {
        expect(gaps[i]).toBe(Math.min(gaps[i - 1]! * 2, 30000));
    }
    // The last two retries sit at the cap instead of doubling again.
    expect(gaps.at(-1)).toBe(30000);
    expect(gaps.at(-2)).toBe(30000);
}

it("doubles a rejected replacement's retry then caps it at thirty seconds", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockImplementation(async () => Response.json({ cursor: "b", refresh: true }));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(false);
    const stop = watchChanges("a", refresh);
    const gaps = await retryGaps(() => refresh.mock.calls.length);
    stop();
    expectDoublingBackoff(gaps);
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
    const gaps = await retryGaps(() => poll.mock.calls.length);
    stop();
    expectDoublingBackoff(gaps);
});

it.each([null, ""])("does not start a poll without a usable token (%s)", (token) => {
    if (token === null) localStorage.removeItem("monori_token");
    else localStorage.setItem("monori_token", token);
    const poll = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", poll);
    const stop = watchChanges("a", refreshLive);
    stop();
    expect(poll).not.toHaveBeenCalled();
});

it("does not consume a change cursor from an unsuccessful response", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ cursor: "wrong", refresh: true }, { status: 503 }))
        .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("a", refresh);
    await vi.advanceTimersByTimeAsync(1000);
    stop();
    expect(refresh).not.toHaveBeenCalled();
    expect(poll.mock.calls.map(([url]) => url)).toEqual([
        "/api/changes?since=a",
        "/api/changes?since=a",
    ]);
});

it("defers a dirty refresh through pending writes and invalidates it on another edit", async () => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    let finish!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
        finish = resolve;
    });
    const poll = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: true }))
        .mockReturnValueOnce(pending)
        .mockResolvedValueOnce(new Response())
        .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn(async (current: () => boolean) => {
        expect(current()).toBe(true);
        await sendWrite("/edit", {}, {});
        return current();
    });
    const stop = watchChanges("a", refresh);
    const write = sendWrite("/edit", {}, {});
    await vi.advanceTimersByTimeAsync(200);
    expect(refresh).not.toHaveBeenCalled();
    finish(new Response());
    await write;
    await vi.advanceTimersByTimeAsync(500);
    stop();
    expect(refresh).toHaveBeenCalledOnce();
    await expect(refresh.mock.results[0]!.value).resolves.toBe(false);
    expect(poll).toHaveBeenCalledTimes(3);
});

it.each(["logout", "hide", "stop"])("does not apply a queued refresh after %s", async (action) => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "session");
    const poll = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: true }))
        .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", poll);
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("a", refresh);
    await vi.advanceTimersByTimeAsync(100);
    if (action === "hide") vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    else if (action === "logout") localStorage.removeItem("monori_token");
    else stop();
    await vi.advanceTimersByTimeAsync(200);
    stop();
    expect(refresh).not.toHaveBeenCalled();
    expect(poll).toHaveBeenCalledOnce();
});
