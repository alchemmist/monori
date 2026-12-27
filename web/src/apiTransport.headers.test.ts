import { afterEach, expect, it, vi } from "vitest";
import { apiFetch } from "./apiTransport.js";
import { availableConnectorsSchema } from "./syncSchemas.js";

afterEach(() => vi.unstubAllGlobals());

it("merges a Headers object with the supplied session without mutating it", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response());
    vi.stubGlobal("fetch", fetch);
    const headers = new Headers({ Accept: "application/json", "X-Revision": "42" });
    await apiFetch("/api/snapshot", { headers }, "session");
    expect(fetch).toHaveBeenCalledWith("/api/snapshot", {
        headers: {
            Authorization: "Bearer session",
            accept: "application/json",
            "x-revision": "42",
        },
    });
    expect(headers.has("Authorization")).toBe(false);
});

it("applies tuple headers in order, retaining the final explicit override", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response());
    vi.stubGlobal("fetch", fetch);
    await apiFetch(
        "/api/snapshot",
        {
            headers: [
                ["Accept", "text/plain"],
                ["Authorization", "Bearer explicit"],
                ["Accept", "application/json"],
            ],
        },
        "original",
    );
    expect(fetch).toHaveBeenCalledWith("/api/snapshot", {
        headers: { Authorization: "Bearer explicit", Accept: "application/json" },
    });
});

it("omits missing connector hints but preserves an explicitly supplied help string", () => {
    const parameter = { name: "account", label: "Account", secret: false, required: true };
    const connector = { bank: "synthetic", kind: "offline", label: "Example" };
    const account = { ...parameter, help: "Use the ledger number" };
    const parsed = availableConnectorsSchema.parse([
        {
            ...connector,
            connectionParams: [{ ...parameter, help: null }],
            accountParams: [account],
        },
    ]);
    expect(parsed).toStrictEqual([
        { ...connector, connectionParams: [parameter], accountParams: [account] },
    ]);
});
