import { afterEach, beforeEach, expect, it, vi } from "vitest";
const request = vi.fn<typeof fetch>();
let api: typeof import("./connectionsApi.js").connectionsApi;
beforeEach(async () => {
    vi.resetModules();
    api = (await import("./connectionsApi.js")).connectionsApi;
    vi.stubGlobal("fetch", request.mockReset());
});
afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

it("uses the available connector identity and scopes deletion to the returned id", async () => {
    const identity = { bank: "bank", kind: "offline" };
    const connector = { ...identity, label: "Bank", connectionParams: [], accountParams: [] };
    const created = {
        ...identity,
        id: 9,
        status: "pending",
        lastSync: null,
        lastError: null,
        hasCredentials: true,
        createdAt: "today",
        updatedAt: "today",
    };
    request
        .mockResolvedValueOnce(Response.json([connector]))
        .mockResolvedValueOnce(Response.json(created))
        .mockResolvedValueOnce(Response.json({ deleted: 9 }));
    expect(await api.connectionsAvailable()).toEqual([connector]);
    const body = { ...identity, credentials: { login: "example" } };
    const { id } = await api.createConnection(body);
    expect(id).toBe(9);
    expect(await api.deleteConnection(id)).toEqual({ deleted: 9 });
    expect(request.mock.calls.map(([url, opts]) => [url, opts?.method, opts?.body])).toEqual([
        ["/api/connections/available", undefined, undefined],
        ["/api/connections", "POST", JSON.stringify(body)],
        ["/api/connections/9", "DELETE", undefined],
    ]);
});

it("accepts parameterized PNG types but rejects missing media and final-run conflicts without retry", async () => {
    const { signal } = new AbortController();
    request
        .mockResolvedValueOnce(
            new Response("png", { headers: { "Content-Type": "IMAGE/PNG  ; charset=binary" } }),
        )
        .mockResolvedValueOnce(new Response())
        .mockResolvedValueOnce(new Response(null, { status: 409 }));
    expect((await api.browserPreview(2, "run", signal)).size).toBe(3);
    await expect(api.browserPreview(2, "run", signal)).rejects.toThrow(
        "Browser preview unavailable",
    );
    await expect(api.browserPreview(2, "run", signal)).rejects.toThrow(
        "Browser preview unavailable",
    );
    expect(request).toHaveBeenCalledTimes(3);
});

it("cancels the starting-preview retry during backoff", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();
    request.mockResolvedValueOnce(new Response(null, { status: 409 }));
    const pending = api.browserPreview(2, "request:one", controller.signal);
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();
    const rejected = expect(pending).rejects.toMatchObject({ name: "AbortError" });
    await vi.advanceTimersByTimeAsync(100);
    await rejected;
    expect(request).toHaveBeenCalledOnce();
});

it("only attaches a preview key when one was supplied for a periodless sync", async () => {
    request.mockImplementation(async () =>
        Response.json({ status: "awaiting_sms", message: null, challenge: null }),
    );
    await api.syncConnection(9);
    await api.syncConnection(9, undefined, "request:one");
    expect(request.mock.calls.map(([, opts]) => opts?.headers)).toEqual([
        {},
        { "X-Sync-Preview-Key": "request:one" },
    ]);
});
