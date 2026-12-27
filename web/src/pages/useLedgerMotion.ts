import { useCallback, useLayoutEffect, useRef, type RefObject } from "react";

const timing = { duration: 150, easing: "cubic-bezier(.25,.7,.3,1)" };

// Animate the painted rows, not their measured heights: the virtual scroller
// must always see the final, fixed-height layout.
export function useLedgerMotion(
    bodyRef: RefObject<HTMLTableSectionElement | null>,
    items: { readonly length: number },
    start: number,
    end: number,
    height: number,
) {
    const previous = useRef<{
        items: { readonly length: number };
        start: number;
        rows: HTMLTableRowElement[];
    } | null>(null);
    // A remeasure after the banner disappears can change only the window end.
    // Update the row snapshot then, without cancelling the active transition.
    const stopMotion = useRef<(() => void) | null>(null);
    const cancel = useCallback(() => {
        stopMotion.current?.();
        stopMotion.current = null;
    }, []);
    useLayoutEffect(() => {
        const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
        const reset = () => {
            cancel();
            previous.current = null;
        };
        preference.addEventListener("change", reset);
        return () => preference.removeEventListener("change", reset);
    }, [cancel]);
    useLayoutEffect(() => cancel, [bodyRef, items, start, height, cancel]);

    useLayoutEffect(() => {
        const body = bodyRef.current;
        if (!body || !canAnimate(body)) {
            cancel();
            previous.current = null;
            return;
        }
        const rows = Array.from(
            body.querySelectorAll<HTMLTableRowElement>("tr.cat-row:not(.tx-row-exit)"),
        );
        const old = previous.current;
        previous.current = { items, start, rows };
        if (!old || old.items === items || old.start !== start) return;

        const before = new Map(old.rows.map((row, i) => [row, i]));
        const after = new Map(rows.map((row, i) => [row, i]));
        // Avoid sweeping a whole screen of rows around on sort or broad searches.
        if (
            rows.filter((row) => !before.has(row)).length > 8 ||
            old.rows.filter((row) => !after.has(row)).length > 8
        )
            return;
        if (items.length === old.items.length && rows.every((row) => before.has(row))) return;
        const animations: Animation[] = [];
        const ghosts: HTMLTableRowElement[] = [];
        const frame = (offset: number, scale: number) => ({
            transform: `translateY(${offset * height}px) scaleY(${scale})`,
            transformOrigin: "top",
            opacity: scale,
        });
        function moveRows() {
            let origin = 0;
            for (const [row, i] of after) {
                const from = before.get(row);
                if (from !== undefined) origin = from + 1;
                if (from === i) continue;
                animations.push(
                    row.animate(
                        [frame((from ?? origin) - i, from === undefined ? 0 : 1), frame(0, 1)],
                        timing,
                    ),
                );
            }
        }

        moveRows();

        // React has detached outgoing rows. Keep only a noninteractive visual
        // copy until the neighbouring rows have closed the gap.
        const animateDepartures = () => {
            let target = 0;
            let widths: number[] | undefined;
            for (const [row, i] of before) {
                const to = after.get(row);
                if (to !== undefined) {
                    target = to + 1;
                    continue;
                }
                if (target >= rows.length && end < items.length) break;
                widths ??= Array.from(
                    body.closest("table")?.querySelectorAll("thead th") ?? [],
                    (th) => th.getBoundingClientRect().width,
                );
                const ghost = document.createElement("tr");
                for (const cell of row.cells) ghost.append(cell.cloneNode(true));
                ghost.inert = true;
                ghost.className = `${row.className} tx-row-exit`;
                ghost.style.top = `${(start + i) * height}px`;
                let column = 0;
                for (const cell of ghost.cells) {
                    const next = column + cell.colSpan;
                    cell.style.width = `${widths.slice(column, next).reduce((a, b) => a + b, 0)}px`;
                    column = next;
                }
                body.append(ghost);
                ghosts.push(ghost);
                const animation = ghost.animate([frame(0, 1), frame(target - i, 0)], timing);
                animation.onfinish = () => ghost.remove();
                animations.push(animation);
            }
        };

        animateDepartures();
        stopMotion.current = () => {
            for (const animation of animations) animation.cancel();
            for (const ghost of ghosts) ghost.remove();
        };
    }, [bodyRef, items, start, end, height, cancel]);
}

function canAnimate(body: HTMLElement) {
    return (
        typeof body.animate === "function" &&
        body.clientWidth > 0 &&
        !window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
}
