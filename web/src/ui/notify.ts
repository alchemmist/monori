import { randomId } from "@mantine/hooks";
import { notifications, notificationsStore } from "@mantine/notifications";
import type { ToastMessage } from "../types.js";

export const neutralToast = "var(--m-text-faint)";

interface ToastListener {
    receive: (toast: { id: string; title: string; message: string; color: string }) => void;
    read: (id: string) => void;
}
const listeners = new Set<ToastListener>();
export function listenToToasts(listener: ToastListener) {
    listeners.add(listener);
    return () => {
        listeners.delete(listener);
    };
}

export function showRecurringReminders(count: number) {
    if (count === 0) return;
    showToast({
        title: `${count} recurring transaction${count === 1 ? " is" : "s are"} due`,
        theme: "info",
    });
}

const COLORS = {
    danger: "var(--m-expense)",
    success: "var(--m-income)",
    warning: "var(--m-warning)",
    info: "var(--m-chart-2)",
};
type ToastTheme = keyof typeof COLORS;

const isToastTheme = (theme: string): theme is ToastTheme => Object.hasOwn(COLORS, theme);

/* Store toasts keep the gravity shape ({ title, content, theme }) so call
 * sites didn't have to change; this maps them onto Mantine notifications. */
export function showToast({ title, content, theme = "" }: ToastMessage) {
    const { notifications: visible, limit } = notificationsStore.getState();
    if (visible.length >= limit) {
        const oldest = visible.find((item) => item.autoClose !== false);
        if (oldest?.id != null) notifications.hide(oldest.id);
    }
    const color = isToastTheme(theme) ? COLORS[theme] : neutralToast;
    const message = content ?? "";
    const id = randomId();
    notifications.show({
        id,
        tabIndex: 0,
        onKeyDown(event) {
            if (
                event.target === event.currentTarget &&
                (event.key === "Enter" || event.key === " ")
            ) {
                event.preventDefault();
                event.currentTarget.click();
            }
        },
        title,
        message,
        color,
        classNames: { root: color === neutralToast ? "glass" : "glass toast-tinted" },
        closeButtonProps: {
            "aria-label": "Dismiss notification",
            onClick(event) {
                event.stopPropagation();
                for (const listener of listeners) listener.read(id);
            },
        },
        onClick() {
            for (const listener of listeners) listener.read(id);
            notifications.updateState(notificationsStore, (items) =>
                items.map((item) => (item.id === id ? { ...item, autoClose: false } : item)),
            );
        },
        autoClose: 5000,
    });
    for (const listener of listeners) listener.receive({ id, title, message, color });
}
