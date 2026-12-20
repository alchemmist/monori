import { notifications, notificationsStore } from "@mantine/notifications";
import type { ToastMessage } from "../types.js";

export const neutralToast = "var(--m-text-faint)";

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
export function showToast({ title, content, theme }: ToastMessage) {
    const { notifications: visible, limit } = notificationsStore.getState();
    if (visible.length >= limit) {
        const oldest = visible.find((item) => item.autoClose !== false);
        if (oldest?.id != null) notifications.hide(oldest.id);
    }
    const color = theme != null && isToastTheme(theme) ? COLORS[theme] : neutralToast;
    notifications.show({
        title,
        message: content ?? "",
        color,
        classNames: { root: color === neutralToast ? "glass" : "glass toast-tinted" },
        closeButtonProps: { "aria-label": "Dismiss notification" },
        onClick(event) {
            if (event.target instanceof Element && event.target.closest("button")) return;
            const id = event.currentTarget.id;
            notifications.updateState(notificationsStore, (items) =>
                items.map((item) => (item.id === id ? { ...item, autoClose: false } : item)),
            );
        },
        autoClose: 5000,
    });
}
