import { renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useLedgerReloadScroll } from "./useLedgerReloadScroll.js";
const key = "monori.ledgerReload";
function reload(top = 720) {
    vi.useFakeTimers();
    vi.stubGlobal("scrollTo", scrollMock);
    vi.stubGlobal("performance", {
        getEntriesByType: () => [{ type: "reload", name: location.href }],
        now: () => Date.now(),
    });
    sessionStorage.setItem(key, JSON.stringify({ href: location.href, top }));
}
const scrollMock = vi.fn();
afterEach(() => {
    scrollMock.mockClear();
    sessionStorage.removeItem(key);
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});
it("saves on pagehide, consumes once and waits for the full ledger", () => {
    reload();
    const hook = renderHook((loading: boolean) => useLedgerReloadScroll(loading), {
        initialProps: true,
    });
    expect(hook.result.current).toBe(true);
    expect(sessionStorage.getItem(key)).toBeNull();
    window.dispatchEvent(new Event("pagehide"));
    expect(sessionStorage.getItem(key)).toContain("720");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
    hook.rerender(false);
    vi.advanceTimersByTime(40);
    expect(scrollMock).toHaveBeenCalledWith({ top: 720, behavior: "instant" });
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    expect(scrollMock).toHaveBeenLastCalledWith({ top: 0 });
});
it.each([true, false])("cancels on keyboard input before restoration (loading: %s)", (loading) => {
    reload();
    const hook = renderHook((busy: boolean) => useLedgerReloadScroll(busy), {
        initialProps: loading,
    });
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "PageDown" }));
    hook.rerender(false);
    vi.advanceTimersByTime(40);
    expect(scrollMock).not.toHaveBeenCalled();
});
it("rejects a stale URL and malformed storage", () => {
    reload();
    for (const value of [
        "{",
        "null",
        "false",
        JSON.stringify({ href: location.href }),
        JSON.stringify({ href: location.href, top: "120" }),
        `{"href":${JSON.stringify(location.href)},"top":1e999}`,
        JSON.stringify({ href: location.href + "?q=x", top: 10 }),
    ]) {
        sessionStorage.setItem(key, value);
        const hook = renderHook(() => useLedgerReloadScroll(false));
        expect(hook.result.current).toBe(false);
        hook.unmount();
    }
});
it("records the actual offset on ordinary page exit", () => {
    vi.stubGlobal("scrollTo", scrollMock);
    vi.stubGlobal("scrollY", 418);
    renderHook(() => useLedgerReloadScroll(false));
    window.dispatchEvent(new Event("pagehide"));
    expect(sessionStorage.getItem(key)).toContain("418");
});
it.each([180, 720])("keeps unreachable offsets when hidden loading fails at %i", (actual) => {
    reload();
    vi.stubGlobal("scrollY", actual);
    const hook = renderHook(({ busy, missing }) => useLedgerReloadScroll(busy, missing), {
        initialProps: { busy: true, missing: true },
    });
    hook.rerender({ busy: false, missing: true });
    vi.advanceTimersByTime(40);
    expect(scrollMock).toHaveBeenCalledWith({ top: 720, behavior: "instant" });
    window.dispatchEvent(new Event("pagehide"));
    expect(sessionStorage.getItem(key)).toContain("720");
    hook.rerender({ busy: false, missing: false });
    vi.advanceTimersByTime(40);
    expect(scrollMock).toHaveBeenCalledTimes(actual === 720 ? 1 : 2);
});
