import { useLayoutEffect, useRef } from "react";
import type { MouseEvent, PointerEvent } from "react";
import type { Id } from "../types.js";

type Key = Id | string;

// Keep the initial selection so reversing a drag restores rows outside the range.
export function useLedgerSelection(
    keys: Pick<(Key | null)[], "length" | "at">,
    selected: Set<Key>,
    setSelected: (next: Set<Key>) => void,
    rowHeight: number,
    onSingleClick?: (id: Key) => void,
) {
    const drag = useRef<{
        click: boolean;
        pointer: number;
        anchor: number;
        end: number;
        original: Set<Key>;
        frame: number;
    } | null>(null);
    const handled = useRef(false);
    const suppressed = useRef<Event | null>(null);
    const stop = () => {
        if (drag.current) cancelAnimationFrame(drag.current.frame);
        drag.current = null;
    };
    useLayoutEffect(() => stop, [keys]);

    function toggle(id: Key) {
        const next = new Set(selected);
        if (!next.delete(id)) next.add(id);
        setSelected(next);
    }

    function onPointerDownCapture(event: PointerEvent<HTMLTableSectionElement>) {
        if (event.button !== 0 || !(event.target instanceof Element)) return;
        handled.current = false;
        const body = event.currentTarget;
        const row = event.target.closest("tr");
        if (row?.parentElement !== body) return;
        const box = row.querySelector<HTMLInputElement>("input[data-selection-index]");
        const inFirstColumn = event.target.closest(".tx-selection") !== null;
        if (!box || (!inFirstColumn && !event.metaKey && !event.ctrlKey)) return;
        event.preventDefault();
        event.stopPropagation();
        const anchor = Number(box.dataset["selectionIndex"]);
        // Capture on the stable tbody: virtualized rows can unmount during a drag.
        body.setPointerCapture(event.pointerId);
        if (inFirstColumn) box.focus({ preventScroll: true });
        handled.current = true;
        drag.current = {
            click: inFirstColumn && selected.size === 0,
            pointer: event.pointerId,
            anchor,
            end: anchor,
            original: selected,
            frame: 0,
        };
        toggle(keys.at(anchor)!);
    }

    function onPointerMove(event: PointerEvent<HTMLTableSectionElement>) {
        const start = drag.current;
        if (!start || start.pointer !== event.pointerId) return;
        const body = event.currentTarget;
        const y = event.clientY;
        cancelAnimationFrame(start.frame);
        const extend = () => {
            const index = Math.floor((y - body.getBoundingClientRect().top) / rowHeight);
            const end = Math.max(0, Math.min(keys.length - 1, index));
            if (start.end !== end) {
                start.click = false;
                start.end = end;
                const next = new Set(start.original);
                const remove = start.original.has(keys.at(start.anchor)!);
                for (let i = Math.min(start.anchor, end); i <= Math.max(start.anchor, end); i++) {
                    const id = keys.at(i);
                    if (id == null) continue;
                    if (remove) next.delete(id);
                    else next.add(id);
                }
                setSelected(next);
            }
            const direction = y < rowHeight ? -1 : y > window.innerHeight - rowHeight ? 1 : 0;
            if (direction) {
                start.frame = requestAnimationFrame(() => {
                    const before = window.scrollY;
                    window.scrollBy(0, direction * 10);
                    if (before !== window.scrollY) extend();
                });
            }
        };
        extend();
    }

    function onClickCapture(event: MouseEvent<HTMLTableSectionElement>) {
        // A pointer selection must not also open the cell editor or toggle twice.
        if (!handled.current || event.detail === 0) return;
        handled.current = false;
        suppressed.current = event.nativeEvent;
        event.preventDefault();
        event.stopPropagation();
    }

    return {
        handlers: {
            onPointerDownCapture,
            onPointerMove,
            onClickCapture,
            onPointerUp(event: PointerEvent<HTMLTableSectionElement>) {
                const start = drag.current;
                if (start?.pointer !== event.pointerId) return;
                stop();
                if (start.click) onSingleClick?.(keys.at(start.anchor)!);
            },
            onPointerCancel: stop,
            onLostPointerCapture: stop,
        },
        onCheckboxChange: (id: Key, event: Event) => {
            if (event === suppressed.current) return;
            toggle(id);
            if (!selected.size) onSingleClick?.(id);
        },
    };
}
