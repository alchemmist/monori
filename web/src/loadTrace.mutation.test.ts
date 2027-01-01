import { afterEach, beforeEach, expect, it, vi } from "vitest";

const send = vi.fn<typeof fetch>();
const response = (parent: string, status = 200) =>
    new Response(null, { status, headers: { "X-Monori-Parent": parent } });
let trace: typeof import("./loadTrace.js");
beforeEach(async () => {
    vi.resetModules();
    trace = await import("./loadTrace.js");
    vi.useFakeTimers();
    localStorage.setItem("monori_token", "active");
    vi.stubGlobal("fetch", send.mockReset().mockResolvedValue(new Response()));
    history.replaceState({}, "", "/");
});
afterEach(() => {
    history.replaceState({}, "", "/");
    localStorage.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

it("attaches a parent only to exact startup resources before the trace deadline", () => {
    const headers = (url: string) => {
        const values = { Authorization: "Bearer active" };
        trace.traceRead(url, values);
        return values;
    };
    trace.beginLoad(response("parent"), "active");
    for (const path of [
        "/api/snapshot",
        "/api/transactions?offset=10",
        "/api/budgets/view?floor=2020",
    ]) {
        expect(headers(path)).toHaveProperty("traceparent", "parent");
    }
    for (const path of ["/prefix/api/snapshot", "/api/transactions/3", "/api/snapshotExtra"])
        expect(headers(path)).not.toHaveProperty("traceparent");
    vi.advanceTimersByTime(120000);
    expect(headers("/api/snapshot")).not.toHaveProperty("traceparent");
});

it("does not leak trace headers after logout, failed auth or a stale login response", () => {
    trace.beginLoad(response("initial"), "active");
    trace.endLoad();
    const headers = { Authorization: "Bearer active" };
    trace.traceRead("/api/snapshot", headers);
    expect(headers).not.toHaveProperty("traceparent");
    trace.beginLoad(response("failed", 401), "active");
    trace.traceRead("/api/snapshot", headers);
    expect(headers).not.toHaveProperty("traceparent");
    trace.beginLoad(response("old"), "old");
    trace.traceRead("/api/snapshot", headers);
    expect(headers).not.toHaveProperty("traceparent");
});

it("reports only a measured budget load, once, at the inclusive paint deadline", () => {
    trace.beginLoad(response("parent"), "active");
    trace.reportBudget();
    vi.advanceTimersByTime(32);
    expect(send).not.toHaveBeenCalled();
    trace.durations.fetch = 14.75;
    vi.advanceTimersByTime(119936);
    trace.reportBudget();
    trace.reportBudget();
    vi.advanceTimersByTime(32);
    expect(send).toHaveBeenCalledExactlyOnceWith(
        "/api/performance/budget?paint=120000&wasm=0&grid=0&fetch=15",
        { method: "POST", headers: { Authorization: "Bearer active", traceparent: "parent" } },
    );
    trace.reportBudget();
    expect(vi.getTimerCount()).toBe(0);
});

it("suppresses telemetry for non-budget landings and missing trace headers", () => {
    trace.durations.fetch = 25;
    trace.beginLoad(new Response(), "active");
    trace.reportBudget();
    vi.advanceTimersByTime(32);
    history.replaceState({}, "", "/transactions");
    trace.beginLoad(response("parent"), "active");
    trace.reportBudget();
    vi.advanceTimersByTime(32);
    expect(send).not.toHaveBeenCalled();
});

it("discards paints after login replacement, trace rotation or the deadline", () => {
    history.replaceState({}, "", "/budget");
    trace.durations.fetch = 25;
    trace.beginLoad(response("original"), "active");
    trace.reportBudget();
    localStorage.setItem("monori_token", "other");
    vi.advanceTimersByTime(32);
    localStorage.setItem("monori_token", "active");
    trace.reportBudget();
    trace.beginLoad(response("new"), "active");
    vi.advanceTimersByTime(120000);
    trace.reportBudget();
    vi.advanceTimersByTime(32);
    expect(send).not.toHaveBeenCalled();
});
