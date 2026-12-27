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
    const [url, init] = fetchMock.mock.calls[0]! as unknown as [string, RequestInit];
    expect(url).toBe("/api/auth/oidc/status");
    expect(init).toMatchObject({ cache: "no-store" });
    expect(init.signal).toBeInstanceOf(AbortSignal);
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
    vi.spyOn(globalThis.Math, "random").mockReturnValue(0.5);
    const delays: number[] = [];
    const realSetTimeout = globalThis.setTimeout;
    vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void, delay?: number) => {
        delays.push(delay ?? 0);
        return realSetTimeout(fn, 0);
    }) as typeof setTimeout);
    const fetchMock = vi
        .spyOn(globalThis, "fetch")
        .mockResolvedValueOnce(new Response("a", { status: 503 }))
        .mockResolvedValueOnce(new Response("b", { status: 500 }))
        .mockResolvedValueOnce(new Response("c", { status: 502 }))
        .mockResolvedValueOnce(new Response("d", { status: 503 }));
    const view = renderHook(() => useLoginPolicy());
    while (delays.length < 5) {
        await act(async () => {
            await new Promise((resolve) => realSetTimeout(resolve, 0));
        });
    }
    // backoff doubles 1000 -> 2000 -> 4000 -> 8000 -> capped 15000, each with 250ms jitter
    expect(delays.slice(0, 5)).toStrictEqual([1250, 2250, 4250, 8250, 15250]);
    expect(view.result.current).toBe("error");
    fetchMock.mockClear();
    fetchMock.mockResolvedValue(ok({ enabled: true, ssoOnly: false }));
    for (let i = 0; i < 10 && view.result.current === "error"; i += 1) {
        await act(async () => {
            await new Promise((resolve) => realSetTimeout(resolve, 0));
        });
    }
    await act(async () => {});
    expect(view.result.current).toStrictEqual({ enabled: true, ssoOnly: false });
    view.unmount();
});

it("stops retrying and aborts the in-flight request once unmounted", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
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
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
        new Response(JSON.stringify({ enabled: true, ssoOnly: false }), { status: 500 }),
    );
    const view = renderHook(() => useLoginPolicy());
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    expect(view.result.current).toBe("error");
    view.unmount();
});

it("falls back to the error state when the payload violates the schema", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(ok({ enabled: "yes", ssoOnly: 3 }));
    const view = renderHook(() => useLoginPolicy());
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    expect(view.result.current).toBe("error");
    view.unmount();
});
