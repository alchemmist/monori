import { MantineProvider } from "@mantine/core";
import { notifications, notificationsStore } from "@mantine/notifications";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NotificationCenter } from "./NotificationCenter.js";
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
        fireEvent.click(card.querySelector("button")!);
        const panel = openInbox();
        expect(panel.getByText("All 6")).toBeInTheDocument();
        expect(panel.getByText("Unread 4")).toBeInTheDocument();
        fireEvent.keyDown(document, { key: "Escape" });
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
        expect(panel.getByText("Yesterday")).toBeInTheDocument();
        expect(panel.getAllByRole("heading", { level: 3 })).toHaveLength(2);
        fireEvent.click(panel.getByText("Reminder 3"));
        expect(panel.getByText("Unread 1")).toBeInTheDocument();
        fireEvent.click(container.querySelector(".inbox-shade")!);
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    it("slides an existing notification up by the height of the arriving card", async () => {
        mount();
        await act(async () => showToast({ title: "First" }));
        const card = screen.getByText("First").closest<HTMLElement>(".mantine-Notification-root")!;
        vi.spyOn(card, "getBoundingClientRect").mockReturnValue(new DOMRect(0, -72, 300, 72));
        const animate = vi.spyOn(card, "animate");
        await act(async () => showToast({ title: "Next" }));
        expect(animate).toHaveBeenCalledWith(
            [{ translate: "0 72px" }, { translate: "0 0" }],
            expect.objectContaining({ duration: 450 }),
        );
    });
});
