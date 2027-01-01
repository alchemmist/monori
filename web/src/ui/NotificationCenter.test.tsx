import { StrictMode } from "react";
import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { act, fireEvent, render, renderHook, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NotificationCenter } from "./NotificationCenter.js";
import { useAnnouncements } from "./useAnnouncements.js";
import { api } from "../api.js";
import { showToast } from "./notify.js";

function mount(scope = "demo") {
    return render(
        <MantineProvider env="test">
            <NotificationCenter scope={scope} />
        </MantineProvider>,
    );
}
function openInbox() {
    fireEvent.click(screen.getByRole("button", { name: /Notifications,/ }));
    return within(screen.getByRole("dialog"));
}

describe("notification center", () => {
    beforeEach(() => localStorage.clear());
    it("moves the tab without opening the inbox and still accepts a tap", () => {
        mount();
        const tab = screen.getByRole("button", { name: /Notifications,/ });
        fireEvent.pointerDown(tab, { pointerId: 1, clientY: 10 });
        fireEvent.pointerMove(tab, { pointerId: 1, clientY: 110 });
        fireEvent.lostPointerCapture(tab, { pointerId: 1 });
        fireEvent.click(tab, { detail: 1 });
        expect(tab.style.top).toContain("100px");
        expect(screen.queryByRole("dialog")).toBeNull();
        fireEvent.pointerDown(tab, { pointerId: 2, clientY: 110 });
        fireEvent.click(tab, { detail: 1 });
        expect(screen.getByRole("dialog")).toBeTruthy();
    });
    it("refreshes only after the last queued change and restores failed changes", async () => {
        const item = {
            id: "release",
            title: "New feature",
            message: "Try rules",
            read: false,
            time: 123,
        };
        const load = vi.spyOn(api, "announcements").mockResolvedValue([item]);
        const mark = vi.spyOn(api, "markAnnouncements").mockRejectedValue(new Error("Offline"));
        try {
            const { result } = renderHook(() => useAnnouncements("user:42", false));
            await act(async () => {});
            expect(result.current.items).toEqual([item]);
            load.mockClear();
            await act(async () => {
                result.current.change([item.id], true);
                result.current.change([item.id], false);
                window.dispatchEvent(new Event("monori:announcements"));
            });
            expect(mark.mock.calls.map(([ids, read]) => [ids, read])).toEqual([
                [[item.id], true],
                [[item.id], false],
            ]);
            expect(load).toHaveBeenCalledTimes(1);
            expect(result.current.items).toEqual([item]);
        } finally {
            load.mockRestore();
            mark.mockRestore();
        }
    });

    it("dismisses each selected delivery on the server", async () => {
        const load = vi.spyOn(api, "announcements").mockResolvedValue([]);
        const remove = vi.spyOn(api, "dismissAnnouncement").mockResolvedValue({ ok: true });
        try {
            const { result } = renderHook(() => useAnnouncements("user:42", false));
            await act(async () => result.current.change(["first", "second"], null));
            expect(remove.mock.calls.map(([id]) => [id])).toEqual([["first"], ["second"]]);
        } finally {
            load.mockRestore();
            remove.mockRestore();
        }
    });

    it("shows a refresh error instead of an empty inbox", async () => {
        const load = vi.spyOn(api, "announcements").mockRejectedValue(new Error("Oops"));
        try {
            mount("user:42");
            const panel = openInbox();
            expect(await panel.findByText("Unable to refresh announcements.")).toBeVisible();
            expect(panel.queryByText("No notifications yet")).toBeNull();
        } finally {
            load.mockRestore();
        }
    });
    it("orders mixed notifications by time and routes individual reads and removals", async () => {
        const item = {
            id: "one",
            title: "Remote",
            message: "Hello",
            time: Date.now() + 4000,
            read: false,
        };
        const load = vi
            .spyOn(api, "announcements")
            .mockResolvedValue([
                item,
                { ...item, id: "two", title: "Earlier", read: true, time: 1 },
            ]);
        const mark = vi.spyOn(api, "markAnnouncements").mockResolvedValue({ ok: true });
        const remove = vi.spyOn(api, "dismissAnnouncement").mockResolvedValue({ ok: true });
        try {
            mount("user:42");
            act(() => showToast({ title: "Local" }));
            const panel = openInbox();
            await panel.findByText("Remote");
            expect(panel.queryByText("Unable to refresh announcements.")).toBeNull();
            expect(
                panel.getAllByRole("article").map((a) => a.querySelector("strong")?.textContent),
            ).toEqual(["Remote", "Local", "Earlier"]);
            await act(async () => fireEvent.click(panel.getByText("Local")));
            expect(mark).not.toHaveBeenCalled();
            await act(async () => fireEvent.click(panel.getByText("Remote")));
            expect(mark).toHaveBeenCalledExactlyOnceWith(["one"], true, null);
            await act(async () => fireEvent.click(panel.getByText("Mark all as read")));
            expect(mark).toHaveBeenLastCalledWith(["one"], true, null);
            await act(async () =>
                fireEvent.click(
                    within(panel.getByText("Local").closest("article")!).getByLabelText(
                        "Delete notification",
                    ),
                ),
            );
            expect(remove).not.toHaveBeenCalled();
        } finally {
            load.mockRestore();
            mark.mockRestore();
            remove.mockRestore();
        }
    });
    it("marks an individual remote card without changing the newer local toast", async () => {
        const item = { id: "one", title: "Server", message: "Details", read: false, time: 1 };
        const load = vi.spyOn(api, "announcements").mockResolvedValue([item]);
        const mark = vi.spyOn(api, "markAnnouncements").mockResolvedValue({ ok: true });
        try {
            mount("user:42");
            act(() => showToast({ title: "Recent" }));
            const panel = openInbox();
            await panel.findByText("Server");
            expect(panel.getAllByRole("article")[0]).toHaveTextContent("Recent");
            await act(async () => fireEvent.click(panel.getByText("Server")));
            expect(mark).toHaveBeenCalledExactlyOnceWith(["one"], true, null);
        } finally {
            load.mockRestore();
            mark.mockRestore();
        }
    });
    it("merges server announcements with local toasts and persists personal actions", async () => {
        const item = {
            id: "release",
            title: "New feature",
            message: "Try rules",
            read: false,
            time: Date.now(),
        };
        const load = vi.spyOn(api, "announcements").mockResolvedValue([item]);
        const mark = vi.spyOn(api, "markAnnouncements").mockImplementation(async () => {
            load.mockResolvedValue([{ ...item, read: true }]);
            return { ok: true };
        });
        const remove = vi.spyOn(api, "dismissAnnouncement").mockImplementation(async () => {
            load.mockResolvedValue([]);
            return { ok: true };
        });
        try {
            mount("user:42");
            act(() => showToast({ title: "Local" }));
            const panel = openInbox();
            await panel.findByText("Try rules");
            expect(panel.getByText("Unread 2")).toBeInTheDocument();
            await act(async () => fireEvent.click(panel.getByText("Mark all as read")));
            expect(mark).toHaveBeenCalledWith([item.id], true, null);
            expect(panel.getByText("Unread 0")).toBeInTheDocument();
            const card = panel.getByText("Try rules").closest("article")!;
            await act(async () =>
                fireEvent.click(within(card).getByLabelText("Delete notification")),
            );
            expect(remove).toHaveBeenCalledWith(item.id, null);
            expect(panel.getByText("All 1")).toBeInTheDocument();
        } finally {
            load.mockRestore();
            mark.mockRestore();
            remove.mockRestore();
        }
    });
    it("releases subscriptions and motion observers across strict-mode remounts", () => {
        const disconnect = vi.spyOn(MutationObserver.prototype, "disconnect");
        const view = render(
            <StrictMode>
                <MantineProvider>
                    <NotificationCenter scope="demo" />
                </MantineProvider>
            </StrictMode>,
        );
        act(() => showToast({ title: "Once" }));
        expect(view.container).toContainElement(screen.getByText("Once"));
        expect(openInbox().getByText("All 1")).toBeInTheDocument();
        disconnect.mockClear();
        view.unmount();
        expect(disconnect).toHaveBeenCalled();
    });
    it("preserves optimistic arrivals during serialized writes and ignores unrelated events", () => {
        const key = "monori:notifications:v1:demo";
        const writes: (() => void)[] = [];
        const locks = {
            request: (name: string, write: () => void) => {
                expect(name).toBe(key);
                writes.push(write);
                return Promise.resolve();
            },
        };
        const original = Object.getOwnPropertyDescriptor(navigator, "locks");
        Object.defineProperty(navigator, "locks", { value: locks, configurable: true });
        try {
            const subscribe = vi.spyOn(window, "addEventListener");
            const cleanup = vi.spyOn(window, "removeEventListener");
            const view = mount();
            act(() => {
                showToast({ title: "One" });
                showToast({ title: "Two" });
            });
            expect(writes).toHaveLength(2);
            expect(screen.getByText("All 2")).toBeInTheDocument();
            act(() => {
                writes[0]!();
            });
            expect(screen.getByText("All 2")).toBeInTheDocument();
            act(() => {
                window.dispatchEvent(new StorageEvent("storage", { key }));
            });
            expect(screen.getByText("All 2")).toBeInTheDocument();
            act(() => {
                writes[1]!();
            });
            const panel = openInbox();
            const item = within(panel.getByText("Two").closest("article")!);
            fireEvent.click(item.getByLabelText("Mark as read"));
            fireEvent.click(item.getByLabelText("Delete notification"));
            act(() => {
                writes[2]!();
            });
            expect(panel.queryByText("Two")).toBeNull();
            act(() => {
                writes[3]!();
            });
            expect(localStorage.getItem(key)).not.toContain("Two");
            localStorage.clear();
            act(() => {
                window.dispatchEvent(new StorageEvent("storage", { key: "other" }));
            });
            expect(screen.getByText("All 1")).toBeInTheDocument();
            view.unmount();
            for (const [name, listener] of subscribe.mock.calls) {
                if (name === "storage") expect(cleanup).toHaveBeenCalledWith(name, listener);
            }
        } finally {
            if (original) Object.defineProperty(navigator, "locks", original);
            else Reflect.deleteProperty(navigator, "locks");
        }
    });
    it("rebases writes on remote deletions and follows storage changes", () => {
        const key = "monori:notifications:v1:demo";
        mount();
        act(() => showToast({ title: "Deleted elsewhere" }));
        localStorage.setItem(key, "[]");
        act(() => showToast({ title: "New" }));
        expect(localStorage.getItem(key)).not.toContain("Deleted elsewhere");
        expect(screen.getByText("All 1")).toBeInTheDocument();
        localStorage.setItem(key, "[]");
        act(() => {
            window.dispatchEvent(new StorageEvent("storage", { key }));
        });
        expect(openInbox().getByText("All 0")).toBeInTheDocument();
    });
    it("does not adopt a late direct toast from outside the active workspace", () => {
        showToast({ title: "Previous admin result" });
        expect(notificationsStore.getState().notifications).toHaveLength(1);
        mount("user:42");
        expect(notificationsStore.getState().notifications).toHaveLength(0);
        expect(screen.queryByText("Previous admin result")).not.toBeInTheDocument();
        expect(openInbox().getByText("No notifications yet")).toBeInTheDocument();
    });
    it("keeps timed-out messages unread across reloads and isolates scopes", () => {
        const view = mount();
        act(() => showToast({ title: "Import failed", theme: "danger" }));
        act(() => {
            notifications.hide(notificationsStore.getState().notifications[0]!.id!);
        });
        view.unmount();
        const other = mount("user:42");
        expect(openInbox().getByText("No notifications yet")).toBeInTheDocument();
        other.unmount();
        mount();
        const panel = openInbox();
        expect(panel.getByText("Import failed")).toBeInTheDocument();
        fireEvent.click(panel.getByText("Unread 1"));
        fireEvent.click(panel.getByLabelText("Mark as read"));
        expect(panel.getByText("All caught up")).toBeInTheDocument();
        fireEvent.click(panel.getByText("All 1"));
        fireEvent.click(panel.getByLabelText("Mark as unread"));
        fireEvent.click(panel.getByText("Mark all as read"));
        expect(panel.getByText("Unread 0")).toBeInTheDocument();
        fireEvent.click(panel.getByLabelText("Delete notification"));
        expect(panel.getByText("No notifications yet")).toBeInTheDocument();
    });
    it("pins from the keyboard without hijacking the dismiss button and restores focus", () => {
        mount();
        act(() => showToast({ title: "Keyboard" }));
        const card = screen.getByText("Keyboard").closest(".mantine-Notification-root")!;
        expect(card).toHaveAttribute("tabindex", "0");
        fireEvent.keyDown(card.querySelector("button")!, { key: "Enter" });
        fireEvent.keyDown(card, { key: "Tab" });
        expect(notificationsStore.getState().notifications[0]?.autoClose).toBe(5000);
        expect(fireEvent.keyDown(card, { key: " ", cancelable: true })).toBe(false);
        expect(fireEvent.keyDown(card, { key: "Enter", cancelable: true })).toBe(false);
        expect(notificationsStore.getState().notifications[0]?.autoClose).toBe(false);
        const panel = openInbox();
        panel.getByText("All 1").focus();
        fireEvent.keyDown(document.body, { key: "Escape", code: "Escape" });
        expect(screen.getByLabelText("Notifications, 0 unread")).toHaveFocus();
    });
    it("cancels the pending timeout even when pinned just before expiry", () => {
        vi.useFakeTimers();
        try {
            mount();
            act(() => showToast({ title: "Late pin" }));
            act(() => {
                vi.advanceTimersByTime(4999);
            });
            fireEvent.click(screen.getByText("Late pin"));
            act(() => {
                vi.advanceTimersByTime(6000);
            });
            expect(notificationsStore.getState().notifications[0]?.autoClose).toBe(false);
            expect(screen.getByText("Late pin")).toBeInTheDocument();
        } finally {
            vi.useRealTimers();
        }
    });
    it("pins on click, preserves pinned cards during a burst and archives manual dismissals as read", () => {
        mount();
        act(() => showToast({ title: "Pinned" }));
        fireEvent.click(screen.getByText("Pinned"));
        expect(notificationsStore.getState().notifications[0]?.autoClose).toBe(false);
        act(() => {
            for (let i = 1; i <= 5; i++) showToast({ title: `Card ${i}` });
        });
        expect(notificationsStore.getState().notifications.map((item) => item.title)).toEqual([
            "Pinned",
            "Card 2",
            "Card 3",
            "Card 4",
            "Card 5",
        ]);
        const card = screen.getByText("Card 5").closest(".mantine-Notification-root")!;
        const pin = vi.spyOn(notifications, "updateState");
        fireEvent.click(card.querySelector("button")!);
        expect(pin).not.toHaveBeenCalled();
        const panel = openInbox();
        expect(panel.getByText("All 6")).toBeInTheDocument();
        expect(panel.getByText("Unread 4")).toBeInTheDocument();
        fireEvent.keyDown(document.body, { key: "Escape", code: "Escape" });
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    it("starts fresh on malformed history and groups older messages by local date", () => {
        const key = "monori:notifications:v1:demo";
        localStorage.setItem(key, "not json");
        const view = mount();
        expect(openInbox().getByText("No notifications yet")).toBeInTheDocument();
        view.unmount();
        const entries = [1, 3].map((days) => {
            const date = new Date();
            date.setDate(date.getDate() - days);
            return {
                id: String(days),
                time: date.getTime(),
                title: `Reminder ${days}`,
                message: "",
                color: "var(--m-text-faint)",
                read: false,
            };
        });
        localStorage.setItem(key, JSON.stringify(entries));
        const { container } = mount();
        const panel = openInbox();
        expect(
            panel.getByText(
                new Date(entries[1]!.time).toLocaleDateString("en-GB", {
                    day: "numeric",
                    month: "long",
                    year: "numeric",
                }),
            ),
        ).toBeInTheDocument();
        expect(panel.getByText("Yesterday")).toBeInTheDocument();
        expect(panel.getAllByRole("heading", { level: 3 })).toHaveLength(2);
        fireEvent.click(panel.getByText("Reminder 3"));
        expect(panel.getByText("Unread 1")).toBeInTheDocument();
        fireEvent.click(container.querySelector(".inbox-shade")!);
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    it("slides an existing notification up by the height of the arriving card", async () => {
        const view = mount();
        const animate = vi.spyOn(HTMLElement.prototype, "animate");
        await act(async () => showToast({ title: "First" }));
        expect(animate).not.toHaveBeenCalled();
        const card = screen.getByText("First").closest<HTMLElement>(".mantine-Notification-root")!;
        vi.spyOn(card, "getBoundingClientRect").mockReturnValue(new DOMRect(0, -72, 300, 72));

        await act(async () => showToast({ title: "Next" }));
        expect(animate).toHaveBeenCalledWith(
            [{ translate: "0 72px" }, { translate: "0 0" }],
            expect.objectContaining({ duration: 450 }),
        );
        const cancel = vi.spyOn(animate.mock.results[0]!.value, "cancel");
        card.style.translate = "0 30px";
        vi.spyOn(card, "getBoundingClientRect").mockReturnValue(new DOMRect(0, -114, 300, 72));
        await act(async () => showToast({ title: "Third" }));
        expect(cancel).toHaveBeenCalledOnce();
        expect(animate).toHaveBeenLastCalledWith(
            [{ translate: "0 102px" }, { translate: "0 0" }],
            expect.objectContaining({ duration: 450 }),
        );
        await act(async () => showToast({ title: "Unchanged" }));
        expect(animate).toHaveBeenCalledTimes(2);
        const original = window.matchMedia.bind(window);
        vi.spyOn(window, "matchMedia").mockImplementation((query) =>
            Object.assign(original(query), { matches: query.includes("reduced-motion") }),
        );
        vi.spyOn(card, "getBoundingClientRect").mockReturnValue(new DOMRect(0, -186, 300, 72));
        await act(async () => showToast({ title: "Reduced" }));
        expect(animate).toHaveBeenCalledTimes(2);
        view.unmount();
    });
    it("leaves drag selection and horizontal wheel events to the browser", () => {
        const { container } = mount();
        act(() => showToast({ title: "Copy this", content: "Some text to select" }));
        const card = screen
            .getByText("Copy this")
            .closest<HTMLElement>(".mantine-Notification-root")!;
        expect(container).toContainElement(card);
        fireEvent.mouseEnter(card);
        expect(fireEvent.wheel(card, { deltaX: 90, deltaY: 0 })).toBe(true);
        fireEvent.pointerDown(card, { button: 0, pointerId: 1, clientX: 12 });
        fireEvent.pointerMove(document, { pointerId: 1, clientX: 160 });
        expect(card.style.getPropertyValue("--notifications-swipe-offset")).toBe("0px");
        fireEvent.pointerUp(document, { pointerId: 1, clientX: 160 });
        expect(notificationsStore.getState().notifications[0]?.autoClose).toBe(5000);
    });
    it("keeps the newest 100 messages and never replays toasts after changing accounts", () => {
        const key = "monori:notifications:v1:demo";
        localStorage.setItem(
            key,
            JSON.stringify(
                Array.from({ length: 105 }, (_, i) => ({
                    id: `old${i}`,
                    title: "Old",
                    message: "",
                    color: "var(--m-text-faint)",
                    read: true,
                    time: Date.now(),
                })),
            ),
        );
        const view = mount();
        expect(screen.getByText("All 100")).toBeInTheDocument();
        act(() => {
            for (let i = 0; i < 101; i++) showToast({ title: `Event ${i}` });
        });
        const panel = openInbox();
        expect(panel.getByText("All 100")).toBeInTheDocument();
        expect(panel.queryByText("Event 0")).toBeNull();
        expect(panel.getAllByRole("article")[0]).toHaveTextContent("Event 100");
        view.unmount();
        expect(notificationsStore.getState().notifications).toHaveLength(0);
        mount("user:2");
        expect(openInbox().getByText("No notifications yet")).toBeInTheDocument();
    });
    it("does not displace any pinned messages and records queued arrivals exactly once", () => {
        mount();
        for (let i = 0; i < 5; i++) {
            act(() => showToast({ title: `Important ${i}` }));
            fireEvent.click(screen.getByText(`Important ${i}`));
        }
        act(() => showToast({ title: "Queued" }));
        expect(notificationsStore.getState().queue).toHaveLength(1);
        expect(screen.queryByText("Queued")).toBeNull();
        fireEvent.click(screen.getAllByLabelText("Dismiss notification")[0]!);
        expect(screen.getByText("Queued")).toBeInTheDocument();
        const panel = openInbox();
        expect(panel.getByText("Unread 1")).toBeInTheDocument();
        expect(panel.getByText("All 6")).toBeInTheDocument();
        fireEvent.click(panel.getAllByLabelText("Delete notification")[0]!);
        expect(notificationsStore.getState().notifications.map((item) => item.title)).not.toContain(
            "Queued",
        );
        expect(panel.getByText("All 5")).toBeInTheDocument();
    });
    it("shows semantic tints, message text, unread indicators and accessible filter state", () => {
        const { container } = mount();
        const tab = screen.getByRole("button", { name: "Notifications, 0 unread" });
        const dot = tab.querySelector("i");
        expect(dot).toHaveAttribute("aria-hidden", "true");
        expect(container.querySelector(".inbox-panel")).toHaveAttribute("inert");
        expect(screen.getByText("All 0")).toHaveAttribute("aria-pressed", "true");
        act(() => showToast({ title: "Plain" }));
        act(() => showToast({ title: "Saved", content: "3 rows", theme: "success" }));
        expect(dot).toHaveAttribute("aria-hidden", "false");
        expect(screen.getByText("Plain").closest(".mantine-Notification-root")).not.toHaveClass(
            "toast-tinted",
        );
        expect(screen.getByText("Saved").closest(".mantine-Notification-root")).toHaveClass(
            "toast-tinted",
        );
        fireEvent.click(screen.getByText("Plain"));
        expect(notificationsStore.getState().notifications[1]?.autoClose).toBe(5000);
        const panel = openInbox();
        expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "true");
        expect(container.querySelector(".inbox-panel")).not.toHaveAttribute("inert");
        expect(panel.getByText("Today")).toBeInTheDocument();
        expect(panel.queryByText("No notifications yet")).toBeNull();
        expect(panel.getByText("All 2")).toHaveAttribute("aria-pressed", "true");
        const saved = panel.getByText("3 rows").closest("article")!;
        expect(saved).toHaveClass("toast-tinted");
        expect(saved.style.getPropertyValue("--notification-color")).toBe("var(--m-income)");
        expect(panel.getByText("Plain").closest("article")).not.toHaveClass("toast-tinted");
        fireEvent.click(panel.getByLabelText("Mark as unread"));
        expect(panel.getByText("Unread 2")).toBeInTheDocument();
        fireEvent.click(panel.getByText("Unread 2"));
        fireEvent.keyDown(document.body, { key: "Enter" });
        expect(screen.getByRole("dialog")).toBeInTheDocument();
        fireEvent.click(tab);
        expect(tab).toHaveAttribute("aria-expanded", "false");
        expect(container.querySelector(".inbox-track")).not.toHaveAttribute("aria-modal");
        fireEvent.click(tab);
        expect(panel.getByText("All 2")).toHaveAttribute("aria-pressed", "true");
        fireEvent.click(panel.getByText("Mark all as read"));
        expect(panel.getByText("Mark all as read")).toBeDisabled();
        expect(dot).toHaveAttribute("aria-hidden", "true");
    });
});

it("keeps a notification drag on the primary pointer and tracks its original grab point", () => {
    mount();
    const tab = screen.getByRole("button", { name: /Notifications,/ });
    const capture = vi.spyOn(tab, "setPointerCapture");
    vi.spyOn(tab, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 100, 30, 42));
    fireEvent.pointerDown(tab, { button: 2, pointerId: 1, clientY: 105 });
    fireEvent.pointerMove(tab, { pointerId: 1, clientY: 120 });
    expect(tab.style.top).toBe("");
    fireEvent.pointerDown(tab, { button: 0, pointerId: 2, clientY: 110 });
    fireEvent.pointerDown(tab, { button: 0, pointerId: 3, clientY: 115 });
    expect(capture).toHaveBeenCalledExactlyOnceWith(2);
    fireEvent.pointerMove(tab, { pointerId: 3, clientY: 136 });
    fireEvent.lostPointerCapture(tab, { pointerId: 3 });
    fireEvent.pointerMove(tab, { pointerId: 2, clientY: 106 });
    expect(tab.style.top).toBe("");
    // Five pixels engages the drag; moving back inside the threshold must not freeze it.
    fireEvent.pointerMove(tab, { pointerId: 2, clientY: 105 });
    expect(tab.style.top).toContain("95px");
    fireEvent.pointerMove(tab, { pointerId: 2, clientY: 109 });
    expect(tab.style.top).toContain("99px");
    fireEvent.lostPointerCapture(tab, { pointerId: 2 });
    fireEvent.pointerMove(tab, { pointerId: 2, clientY: 175 });
    expect(tab.style.top).toContain("99px");
    fireEvent.click(tab, { detail: 1 });
    expect(tab).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(tab, { detail: 0 });
    expect(screen.getByRole("dialog", { name: "Notifications" })).toBeVisible();
});

it("handles an ordinary notification click even without preceding pointer capture", () => {
    mount();
    const tab = screen.getByRole("button", { name: /Notifications,/ });
    fireEvent.lostPointerCapture(tab, { pointerId: 9 });
    fireEvent.click(tab, { detail: 1 });
    expect(tab).toHaveAttribute("aria-expanded", "true");
});
