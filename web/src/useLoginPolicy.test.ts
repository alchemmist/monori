import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useLoginPolicy } from "./useLoginPolicy.js";

const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });

afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
});

it("fetches the OIDC status without caches and returns the parsed policy", async () => {
    const fetchMock = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(ok({ enabled: true, ssoOnly: true }));
    const view = renderHook(() => useLoginPolicy());
    await waitFor(() =>
        expect(view.result.current).toStrictEqual({ enabled: true, ssoOnly: true }),
    );
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/auth/oidc/status");
    expect(init).toMatchObject({ cache: "no-store" });
    expect(init?.signal).toBeInstanceOf(AbortSignal);
    view.unmount();
});

it("defaults ssoOnly to false when the server omits it", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(ok({ enabled: false }));
    const view = renderHook(() => useLoginPolicy());
    await waitFor(() =>
        expect(view.result.current).toStrictEqual({ enabled: false, ssoOnly: false }),
    );
    view.unmount();
});

it("surfaces errors and retries with growing, capped backoff until success", async () => {
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0.5);
    const fetchMock = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(new Response(null, { status: 503 }));
    const view = renderHook(() => useLoginPolicy());
    await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
    });
    const delays = [1250, 2250, 4250, 8250, 15250, 15250];
    for (const [index, delay] of delays.entries()) {
        await act(async () => {
            await vi.advanceTimersByTimeAsync(delay - 1);
        });
        expect(view.result.current).toBe("error");
        expect(fetchMock).toHaveBeenCalledTimes(index + 1);
        if (index === delays.length - 1) fetchMock.mockResolvedValueOnce(ok({ enabled: true }));
        await act(async () => {
            await vi.advanceTimersByTimeAsync(1);
        });
        expect(fetchMock).toHaveBeenCalledTimes(index + 2);
    }
    expect(view.result.current).toStrictEqual({ enabled: true, ssoOnly: false });
    view.unmount();
});

it("aborts an in-flight request on unmount", () => {
    const fetchMock = vi
        .spyOn(globalThis, "fetch")
        .mockImplementation(() => new Promise<Response>(() => {}));
    const view = renderHook(() => useLoginPolicy());
    const signal = fetchMock.mock.calls[0]?.[1]?.signal;
    expect(signal?.aborted).toBe(false);
    view.unmount();
    expect(signal?.aborted).toBe(true);
});

it("cancels the scheduled retry on unmount", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValue(new Response("down", { status: 500 }));
    const view = renderHook(() => useLoginPolicy());
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    view.unmount();
    const before = fetchMock.mock.calls.length;
    await act(async () => vi.advanceTimersByTimeAsync(60000));
    expect(fetchMock.mock.calls.length).toBe(before);
    expect(vi.getTimerCount()).toBe(0);
});

it("treats a non-ok response as unavailability even with a policy-looking body", async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
        new Response(JSON.stringify({ enabled: true, ssoOnly: false }), { status: 500 }),
    );
    const view = renderHook(() => useLoginPolicy());
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    expect(view.result.current).toBe("error");
    view.unmount();
});

it("falls back to the error state when the payload violates the schema", async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(ok({ enabled: "yes", ssoOnly: 3 }));
    const view = renderHook(() => useLoginPolicy());
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    expect(view.result.current).toBe("error");
    view.unmount();
});
