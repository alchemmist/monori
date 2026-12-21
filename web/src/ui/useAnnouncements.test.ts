import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import * as notify from "./notify.js";
import { useAnnouncements } from "./useAnnouncements.js";

const item = { id: "one", title: "Release", message: "Hello", read: false, time: 123 };
const other = { ...item, id: "two" };
const items = [item, other];
const tick = async () =>
    act(async () => {
        await Promise.resolve();
    });
function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (error: Error) => void;
    const promise = new Promise<T>((yes, no) => {
        resolve = yes;
        reject = no;
    });
    return { promise, resolve, reject };
}
afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    localStorage.clear();
});
it("loads on open, visible ticks and delivery, removing all listeners on unmount", async () => {
    vi.useFakeTimers();
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const removeDoc = vi.spyOn(document, "removeEventListener");
    const removeWin = vi.spyOn(window, "removeEventListener");
    const view = renderHook((open: boolean) => useAnnouncements("user:1", open), {
        initialProps: false,
    });
    await tick();
    expect(load).toHaveBeenCalledTimes(1);
    view.rerender(true);
    await tick();
    expect(load).toHaveBeenCalledTimes(2);
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    await act(async () => vi.advanceTimersByTimeAsync(60000));
    expect(load).toHaveBeenCalledTimes(2);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event("visibilitychange"));
    await tick();
    expect(load).toHaveBeenCalledTimes(3);
    window.dispatchEvent(new Event("monori:announcements"));
    await tick();
    expect(load).toHaveBeenCalledTimes(4);
    await act(async () => vi.advanceTimersByTimeAsync(60000));
    expect(load).toHaveBeenCalledTimes(5);
    const change = view.result.current.change;
    view.unmount();
    expect(removeDoc).toHaveBeenCalledWith("visibilitychange", expect.any(Function));
    expect(removeWin).toHaveBeenCalledWith("monori:announcements", expect.any(Function));
    expect(vi.getTimerCount()).toBe(0);
    const mark = vi.spyOn(api, "markAnnouncements").mockResolvedValue({ ok: true });
    change([item.id], true);
    await tick();
    expect(mark).not.toHaveBeenCalled();
});
it("never requests deliveries or writes in demo", async () => {
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const mark = vi.spyOn(api, "markAnnouncements").mockResolvedValue({ ok: true });
    const view = renderHook(() => useAnnouncements("demo", true));
    await act(async () => view.result.current.change([item.id], true));
    expect(load).not.toHaveBeenCalled();
    expect(mark).not.toHaveBeenCalled();
});
it("recovers after a failed refresh and ignores superseded failures and results", async () => {
    const older = deferred<typeof items>();
    const late = deferred<typeof items>();
    vi.spyOn(api, "announcements")
        .mockRejectedValueOnce(new Error("Offline"))
        .mockReturnValueOnce(older.promise)
        .mockReturnValueOnce(late.promise)
        .mockResolvedValue(items);
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    expect(result.current.unavailable).toBe(true);
    for (let i = 0; i < 3; i++) window.dispatchEvent(new Event("monori:announcements"));
    await tick();
    expect(result.current.unavailable).toBe(false);
    expect(result.current.items).toEqual(items);
    late.reject(new Error("late"));
    older.resolve([]);
    await tick();
    expect(result.current.items).toEqual(items);
    expect(result.current.unavailable).toBe(false);
});
it("keeps optimistic changes while an older read completes, batches at 100 and reconciles once", async () => {
    const older = deferred<typeof items>();
    const save = deferred<{ ok: boolean }>();
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const mark = vi
        .spyOn(api, "markAnnouncements")
        .mockReturnValueOnce(save.promise)
        .mockResolvedValue({ ok: true });
    const remove = vi.spyOn(api, "dismissAnnouncement").mockResolvedValue({ ok: true });
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    act(() => result.current.change([], true));
    await tick();
    expect(load).toHaveBeenCalledTimes(1);
    load.mockReturnValueOnce(older.promise);
    window.dispatchEvent(new Event("monori:announcements"));
    const ids = [item.id, ...Array.from({ length: 199 }, (_, i) => String(i))];
    act(() => result.current.change(ids, true));
    await tick();
    expect(result.current.items).toEqual([{ ...item, read: true }, other]);
    act(() => result.current.change([other.id], null));
    older.resolve(items);
    await tick();
    expect(result.current.items).toEqual([{ ...item, read: true }]);
    expect(remove).not.toHaveBeenCalled();
    load.mockResolvedValue([{ ...item, read: true }]);
    save.resolve({ ok: true });
    await tick();
    expect(mark.mock.calls.map(([ids, read]) => [ids, read])).toEqual([
        [ids.slice(0, 100), true],
        [ids.slice(100), true],
    ]);
    expect(remove).toHaveBeenCalledExactlyOnceWith(other.id, null);
    expect(load).toHaveBeenCalledTimes(3);
});
it("stops a batch and skips refresh after a token swap", async () => {
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const remove = vi.spyOn(api, "dismissAnnouncement").mockImplementation(async () => {
        localStorage.setItem("monori_token", "next");
        return { ok: true };
    });
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    await act(async () => result.current.change([item.id, other.id], null));
    expect(remove).toHaveBeenCalledExactlyOnceWith(item.id, null);
    expect(result.current.items).toEqual([other]);
    expect(load).toHaveBeenCalledTimes(1);
});
it("does not toast a stale error after a token swap", async () => {
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const toast = vi.spyOn(notify, "showToast").mockImplementation(() => {});
    const save = deferred<{ ok: boolean }>();
    const mark = vi.spyOn(api, "markAnnouncements").mockReturnValue(save.promise);
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    act(() => result.current.change([item.id], true));
    await tick();
    localStorage.setItem("monori_token", "next");
    save.reject(new Error("late"));
    await tick();
    act(() => result.current.change([other.id], true));
    await tick();
    expect(result.current.items[1]).toEqual(other);
    expect(mark).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledTimes(1);
    expect(toast).not.toHaveBeenCalled();
});
it.each([true, false])("discards stale session refreshes (failure: %s)", async (fail) => {
    const pending = deferred<typeof items>();
    vi.spyOn(api, "announcements").mockReturnValue(pending.promise);
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    localStorage.setItem("monori_token", "next");
    if (fail) pending.reject(new Error("late"));
    else pending.resolve(items);
    await tick();
    expect(result.current.items).toEqual([]);
    expect(result.current.unavailable).toBe(false);
});
it("reports a failed write to its owner", async () => {
    vi.spyOn(api, "announcements").mockResolvedValue(items);
    vi.spyOn(api, "markAnnouncements").mockRejectedValue(new Error("Offline"));
    const toast = vi.spyOn(notify, "showToast").mockImplementation(() => {});
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    await act(async () => result.current.change([item.id], true));
    expect(toast).toHaveBeenCalledExactlyOnceWith({
        title: "Could not update notification",
        theme: "danger",
    });
    expect(result.current.items).toEqual(items);
});

it("continues processing after error reporting fails", async () => {
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const mark = vi
        .spyOn(api, "markAnnouncements")
        .mockRejectedValueOnce(new Error("Offline"))
        .mockResolvedValue({ ok: true });
    vi.spyOn(notify, "showToast").mockImplementation(() => {
        throw new Error("Unavailable");
    });
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    const stale = deferred<typeof items>();
    load.mockReturnValueOnce(stale.promise);
    await act(async () => result.current.change([item.id], true));
    expect(result.current.unavailable).toBe(true);
    await act(async () => result.current.change([other.id], true));
    expect(mark).toHaveBeenCalledTimes(2);
    expect(result.current.unavailable).toBe(false);
    stale.resolve([]);
    await tick();
    expect(result.current.items).toEqual(items);
});
it("does not report a queue failure in a replacement session", async () => {
    vi.spyOn(api, "announcements").mockResolvedValue(items);
    vi.spyOn(api, "markAnnouncements").mockRejectedValue(new Error("Offline"));
    vi.spyOn(notify, "showToast").mockImplementation(() => {
        localStorage.setItem("monori_token", "next");
        throw new Error("Unavailable");
    });
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    await act(async () => result.current.change([item.id], true));
    expect(result.current.unavailable).toBe(false);
});

it("loads only once when mounted open, then refreshes on reopen", async () => {
    const load = vi.spyOn(api, "announcements").mockResolvedValue(items);
    const view = renderHook((open: boolean) => useAnnouncements("user:1", open), {
        initialProps: true,
    });
    await tick();
    expect(load).toHaveBeenCalledTimes(1);
    expect(view.result.current.items).toEqual(items);
    view.rerender(false);
    await tick();
    expect(load).toHaveBeenCalledTimes(1);
    view.rerender(true);
    await tick();
    expect(load).toHaveBeenCalledTimes(2);
});
it("rolls back only failed and unsent deletions when reconciliation is offline", async () => {
    const load = vi
        .spyOn(api, "announcements")
        .mockResolvedValueOnce(items)
        .mockRejectedValue(new Error("Offline"));
    vi.spyOn(notify, "showToast").mockImplementation(() => {});
    vi.spyOn(api, "dismissAnnouncement")
        .mockResolvedValueOnce({ ok: true })
        .mockRejectedValue(new Error("Offline"));
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    await act(async () => result.current.change([item.id, other.id], null));
    expect(load).toHaveBeenCalledTimes(2);
    expect(result.current.unavailable).toBe(true);
    expect(result.current.items).toEqual([other]);
});
it("keeps completed batches and later edits while rolling back a failed mark offline", async () => {
    const messages = Array.from({ length: 102 }, (_, i) => ({ ...item, id: String(i) }));
    vi.spyOn(api, "announcements")
        .mockResolvedValueOnce(messages)
        .mockRejectedValue(new Error("Offline"));
    vi.spyOn(notify, "showToast").mockImplementation(() => {});
    const last = deferred<{ ok: boolean }>();
    vi.spyOn(api, "markAnnouncements")
        .mockResolvedValueOnce({ ok: true })
        .mockRejectedValueOnce(new Error("Offline"))
        .mockReturnValueOnce(last.promise);
    const { result } = renderHook(() => useAnnouncements("user:1", false));
    await tick();
    act(() => {
        result.current.change(
            messages.map((row) => row.id),
            true,
        );
        result.current.change(["101"], true);
    });
    await tick();
    const expected = messages.map((row) => ({ ...row, read: row.id !== "100" }));
    expect(result.current.items).toEqual(expected);
    last.resolve({ ok: true });
    await tick();
    expect(result.current.items).toEqual(expected);
    expect(result.current.unavailable).toBe(true);
});
