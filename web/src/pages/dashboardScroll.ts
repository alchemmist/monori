import type { EventCallback } from "react-grid-layout";

const edge = 72;
const maxSpeed = 360; // CSS pixels per second, independent of display refresh rate.

export function createDashboardScroll() {
    let frame: number | undefined;
    let previous = 0;
    let remainder = 0;
    let speed = 0;
    let pointer: MouseEvent | TouchEvent | undefined;

    function stop() {
        if (frame !== undefined) cancelAnimationFrame(frame);
        frame = undefined;
        pointer = undefined;
        remainder = 0;
    }

    function tick(now: number) {
        if (!pointer) return;
        const elapsed = Math.min(32, Math.max(0, now - previous));
        previous = now;
        remainder += (speed * elapsed) / 1000;
        const dy = Math.trunc(remainder);
        remainder -= dy;
        frame = requestAnimationFrame(tick);
        if (!dy) return;
        const before = window.scrollY;
        window.scrollBy({ top: dy, behavior: "instant" });
        if (window.scrollY === before) return stop();
        // Recompute the grid-relative position even when the pointer is stationary.
        document.dispatchEvent(
            pointer instanceof MouseEvent
                ? new MouseEvent("mousemove", pointer)
                : new TouchEvent("touchmove", {
                      touches: Array.from(pointer.touches),
                      targetTouches: Array.from(pointer.targetTouches),
                      changedTouches: Array.from(pointer.changedTouches),
                  }),
        );
    }

    const onDrag: EventCallback = (_layout, _before, _next, _placeholder, event) => {
        if (event instanceof MouseEvent) pointer = event;
        else if (typeof TouchEvent !== "undefined" && event instanceof TouchEvent) pointer = event;
        else return;
        const y = pointer instanceof MouseEvent ? pointer.clientY : pointer.touches[0]?.clientY;
        if (y === undefined) return stop();
        const distance = Math.min(y, window.innerHeight - y);
        if (distance >= edge) return stop();
        const direction = y < window.innerHeight / 2 ? -1 : 1;
        speed = direction * maxSpeed * (1 - Math.max(0, distance) / edge);
        if (frame === undefined) {
            previous = performance.now();
            frame = requestAnimationFrame(tick);
        }
    };
    return { onDrag, onDragStop: stop };
}
