import { afterEach, expect, it, vi } from "vitest";
import { apiFetch, ApiConflict, json } from "./apiTransport.js";
import { okResponseSchema } from "./apiSchemas.js";

afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
});

it("omits an empty session and keeps explicit request headers", async () => {
    const request = vi.fn<typeof fetch>().mockResolvedValue(new Response());
    vi.stubGlobal("fetch", request);
    await apiFetch("/api/snapshot", { headers: { Accept: "application/json" } }, "");
    expect(request).toHaveBeenCalledWith("/api/snapshot", {
        headers: { Accept: "application/json" },
    });
});

it("invalidates persistent pages on session expiry but not for a stale response", async () => {
    const remove = vi.fn().mockResolvedValue(true);
    vi.stubGlobal("caches", { delete: remove });
    vi.stubGlobal("location", { replace: vi.fn() });
    localStorage.setItem("monori_token", "new");
    const expired = () => Response.json({ detail: "expired" }, { status: 401 });
    await expect(json(okResponseSchema, "old")(expired())).rejects.toMatchObject({
        message: "expired",
        cause: 401,
    });
    expect(remove).not.toHaveBeenCalled();
    await expect(json(okResponseSchema, "new")(expired())).rejects.toMatchObject({
        message: "expired",
        cause: 401,
    });
    expect(remove).toHaveBeenCalledExactlyOnceWith("monori-ledger-v1");
    expect(localStorage.getItem("monori_token")).toBeNull();
});

it("retains the conflict status for null, scalar or malformed details", async () => {
    for (const body of [
        null,
        "retry",
        42,
        { detail: null },
        { detail: { reason: "missing_baseline", accountIds: ["bad"] } },
    ]) {
        const response = Response.json(body, { status: 409, statusText: "Conflict" });
        const failure = json(okResponseSchema)(response);
        await expect(failure).rejects.toBeInstanceOf(ApiConflict);
        await expect(failure).rejects.toThrow("409 Conflict");
    }
});
