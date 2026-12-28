import {
    cloneLayout,
    collides,
    verticalCompactor,
    type Compactor,
    type EventCallback,
    type Layout,
    type LayoutItem,
} from "react-grid-layout";

function sameRows(a: LayoutItem, b: LayoutItem) {
    return a.y < b.y + b.h && b.y < a.y + a.h;
}

// Always project from the start of the gesture, so pulling back restores neighbors.
export function resizeLayout(
    start: Layout,
    before: LayoutItem,
    next: LayoutItem,
    cols: number,
): Layout {
    const active = { ...before, x: next.x, w: next.w, h: next.h };
    const left = active.x < before.x;
    const right = active.x + active.w > before.x + before.w;
    const layout = start.map((item) => {
        if (item.i === active.i) return { ...active, static: true };
        if (!collides(item, active) || !sameRows(item, before) || item.static === true) return item;
        const pushLeft = left && item.x + item.w <= before.x;
        const pushRight = right && item.x >= before.x + before.w;
        if (!pushLeft && !pushRight) return item;
        // Stop at the next obstacle rather than moving the whole row.
        function obstacleLimit() {
            let limit = pushLeft ? 0 : cols - item.w;
            for (const other of start) {
                if (!sameRows(item, other)) continue;
                if (pushLeft && other.x + other.w <= item.x)
                    limit = Math.max(limit, other.x + other.w);
                if (pushRight && other.x >= item.x + item.w)
                    limit = Math.min(limit, other.x - item.w);
            }

            return limit;
        }

        const limit = obstacleLimit();
        const x = pushLeft
            ? Math.max(limit, active.x - item.w)
            : Math.min(limit, active.x + active.w);
        return { ...item, x };
    });
    // Any remaining collision is resolved vertically, with the resized card pinned.
    return verticalCompactor
        .compact(layout, cols)
        .map((item) => (item.i === active.i ? active : item));
}

export function createResizeBehavior() {
    let start: Layout | null = null;
    let pending: { layout: Layout; before: LayoutItem; next: LayoutItem } | null = null;
    const onResizeStart: EventCallback = (layout) => {
        pending = null;
        start = cloneLayout(layout);
    };
    const onResize: EventCallback = (layout, before, next) => {
        if (before && next) pending = { layout, before, next };
    };
    const onResizeStop: EventCallback = () => {
        start = null;
        pending = null;
    };
    const compactor: Compactor = {
        ...verticalCompactor,
        compact(layout, cols) {
            if (start && pending?.layout === layout)
                return resizeLayout(start, pending.before, pending.next, cols);
            return verticalCompactor.compact(layout, cols);
        },
    };
    return { compactor, onResizeStart, onResize, onResizeStop };
}
