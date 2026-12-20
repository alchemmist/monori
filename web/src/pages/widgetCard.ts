import type { ReactNode } from "react";

// Minimum outer dimensions in CSS pixels. The grid converts them to track counts.
export function widgetCard(minWidth: number, minHeight: number, node: ReactNode) {
    return { minWidth, minHeight, node };
}
export type WidgetCard = ReturnType<typeof widgetCard>;

// Observe the unscaled text as well as the available space: values can change
// without a resize (account filters, year selection, or a font finishing loading).
export function fitNumber(text: HTMLSpanElement | null) {
    const slot = text?.parentElement;
    const card = slot?.parentElement;
    if (!text || !slot || !card?.closest(".dash-grid-card")) return;
    const observer = new ResizeObserver(() => {
        const scale = Math.min(1, slot.clientWidth / Math.max(1, text.offsetWidth));
        const transform = scale < 1 ? `scale(${scale})` : "";
        if (text.style.transform !== transform) text.style.transform = transform;
        if (card.classList.contains("kpi")) {
            card.removeAttribute("data-tight");
            const last = card.lastElementChild;
            if (!(last instanceof HTMLElement)) return;
            if (last.offsetTop + last.offsetHeight > card.clientHeight - 4)
                card.setAttribute("data-tight", "");
        }
    });
    observer.observe(text);
    observer.observe(slot);
    observer.observe(card, { box: "border-box" });
    return () => observer.disconnect();
}
