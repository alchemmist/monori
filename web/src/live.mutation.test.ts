import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { sendWrite, watchChanges } from "./live.js";

const request = vi.fn<typeof fetch>();
beforeEach(() => {
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "token");
    vi.stubGlobal("fetch", request.mockReset());
});
afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

it("coalesces a rejected write and a lost reply even when the change stream suppresses echoes", async () => {
    request
        .mockResolvedValueOnce(Response.json({ cursor: "next", refresh: false }))
        .mockResolvedValueOnce(new Response(null, { status: 409 }))
        .mockRejectedValueOnce(new Error("offline"))
        .mockResolvedValueOnce(new Response(null, { status: 401 }));
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("previous", refresh);
    const conflict = sendWrite("/edit", { method: "PATCH" }, {});
    const lost = sendWrite("/edit", { method: "PATCH" }, {});
    await expect(lost).rejects.toThrow("offline");
    expect((await conflict).status).toBe(409);
    await vi.advanceTimersByTimeAsync(199);
    expect(refresh).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(refresh).toHaveBeenCalledOnce();
    expect(request.mock.calls[3]?.[0]).toBe("/api/changes?since=next");
    stop();
});

it("immediately advances past a successful write echo without refreshing", async () => {
    request
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: false }))
        .mockResolvedValueOnce(new Response())
        .mockResolvedValueOnce(new Response(null, { status: 403 }));
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("a", refresh);
    await sendWrite("/edit", { method: "PATCH" }, {});
    await vi.advanceTimersByTimeAsync(0);
    expect(request.mock.calls[2]?.[0]).toBe("/api/changes?since=b");
    expect(refresh).not.toHaveBeenCalled();
    stop();
});

it("does not leave a backoff running when a capacity response arrives after stop", async () => {
    request.mockResolvedValueOnce(new Response(null, { status: 429 }));
    const stop = watchChanges("a", vi.fn());
    stop();
    await vi.advanceTimersByTimeAsync(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(request).toHaveBeenCalledOnce();
});

it("refreshes after a conflict even when the stream reports no change", async () => {
    request
        .mockResolvedValueOnce(Response.json({ cursor: "b", refresh: false }))
        .mockResolvedValueOnce(new Response(null, { status: 409 }))
        .mockResolvedValueOnce(new Response(null, { status: 401 }));
    const refresh = vi.fn().mockResolvedValue(true);
    const stop = watchChanges("a", refresh);
    await sendWrite("/edit", { method: "PATCH" }, {});
    await vi.advanceTimersByTimeAsync(200);
    expect(refresh).toHaveBeenCalledOnce();
    stop();
});

it("does not back off a failed poll from a previous login", async () => {
    request.mockRejectedValueOnce(new Error("offline"));
    const stop = watchChanges("a", vi.fn());
    localStorage.setItem("monori_token", "replacement");
    await vi.advanceTimersByTimeAsync(0);
    expect(vi.getTimerCount()).toBe(0);
    stop();
});
