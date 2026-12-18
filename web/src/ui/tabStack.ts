/**
 * Module-level registry of mounted tabs so each one knows its offset from the
 * right edge; a context provider would demand wrapping the app for what is a
 * handful of fixed-position elements. Lives outside Tab.jsx so the component
 * file only exports components (fast refresh).
 */

export const TAB_WIDTH = 420;
export const TAB_STRIP_WIDTH = 34;

interface StackTab {
    id: string | number;
    width: number;
    element?: HTMLElement | undefined;
}

const tabs: StackTab[] = [];

// Anchor every left edge to the viewport's right edge. Publish all targets in
// one write-only pass; the browser interpolates the same delta for every card.
function layout(from: number, animate: boolean) {
    let edge = 0;
    for (const [index, tab] of tabs.entries()) {
        edge += tab.width;
        if (!tab.element) continue;
        const style = tab.element.style;
        if (!animate) style.zIndex = String(120 + tabs.length - index);
        if (index < from) continue;
        style.transitionProperty = animate ? "transform" : "none";
        style.transform = `translateX(${-edge}px)`;
    }
}

export function syncTabOrder() {
    const ordered = [...tabs].sort((a, b) => {
        if (!a.element || !b.element || a === b) return 0;
        return a.element.compareDocumentPosition(b.element) & Node.DOCUMENT_POSITION_PRECEDING
            ? 1
            : -1;
    });
    if (ordered.every((tab, i) => tabs[i] === tab)) return;
    tabs.splice(0, tabs.length, ...ordered);
    layout(0, false);
}

/** Right-edge offset of tab `id`: earlier-mounted tabs sit at the edge, so a
 * later tab is pushed left by the summed widths of everything before it. */
export function computeOffset(tabs: StackTab[], id: string | number) {
    let offset = 0;
    for (const t of tabs) {
        if (t.id === id) return offset;
        offset += t.width;
    }
    return offset;
}

export function offsetOf(id: string | number) {
    return computeOffset(tabs, id);
}

export function registerTab(id: string | number, width: number, element?: HTMLElement) {
    tabs.push({ id, width, element });
    layout(tabs.length - 1, false);
}

export function resizeTab(id: string | number, width: number, animate = false) {
    const index = tabs.findIndex((tab) => tab.id === id);
    const tab = tabs[index];
    if (!tab || tab.width === width) return;
    tab.width = width;
    layout(index, animate);
}

export function unregisterTab(id: string | number) {
    const index = tabs.findIndex((tab) => tab.id === id);
    if (index < 0) return;
    tabs.splice(index, 1);
    layout(0, false);
}
