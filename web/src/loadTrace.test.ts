import { afterEach, expect, it, vi } from "vitest";
import { beginLoad, endLoad, durations, traceRead, reportBudget } from "./loadTrace.js";

afterEach(() => {
    localStorage.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
});
it("joins only startup reads for this login and reports numeric durations once after paint", async () => {
    vi.useFakeTimers();
    window.history.replaceState({}, "", "/budget");
    const send = vi.fn().mockRejectedValue(new Error("offline"));
    vi.stubGlobal("fetch", send);
    localStorage.setItem("monori_token", "current");
    const response = new Response(null, { headers: { "X-Monori-Parent": "parent" } });
    beginLoad(response, "current");
    const headers = { Authorization: "Bearer current" };
    traceRead("/api/transactions/12", headers);
    expect(headers).not.toHaveProperty("traceparent");
    traceRead("/api/snapshot?light=1", headers);
    expect(headers).toHaveProperty("traceparent", "parent");
    const stale = { Authorization: "Bearer other" };
    traceRead("/api/budgets/view?floor=2020", stale);
    expect(stale).not.toHaveProperty("traceparent");
    Object.assign(durations, { fetch: 55, grid: 2, wasm: 19 });
    reportBudget();
    localStorage.removeItem("monori_token");
    await vi.advanceTimersByTimeAsync(48);
    expect(send).not.toHaveBeenCalled();
    localStorage.setItem("monori_token", "current");
    reportBudget();
    reportBudget();
    await vi.advanceTimersByTimeAsync(48);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith("/api/performance/budget?paint=80&wasm=19&grid=2&fetch=55", {
        method: "POST",
        headers,
    });
    reportBudget();
    await vi.advanceTimersByTimeAsync(120000);
    const expired = { Authorization: "Bearer current" };
    traceRead("/api/transactions", expired);
    expect(expired).not.toHaveProperty("traceparent");
    endLoad();
    window.history.replaceState({}, "", "/transactions");
    beginLoad(response, "current");
    window.history.replaceState({}, "", "/");
    expect(send).toHaveBeenCalledTimes(1);
});
