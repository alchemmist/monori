import { flushSync } from "react-dom";

// Like the category board, use a pointer-following copy and a dashed slot.
// Measure once in document coordinates so scrolling and animations don't move hit targets.
export function dragPriority(
    event: React.PointerEvent<HTMLElement>,
    move: (from: number, to: number) => void,
) {
    if (!event.isPrimary || event.button !== 0) return;
    const handle = event.currentTarget,
        row = handle.closest<HTMLElement>("[data-priority]")!;
    const parent = row.parentElement!;
    const items = Array.from(parent.querySelectorAll<HTMLElement>("[data-priority]"));
    const valid = () => parent.isConnected && items.every((el) => el.parentElement === parent);
    if (items.length < 2) return;
    event.preventDefault();
    const from = items.indexOf(row),
        rect = row.getBoundingClientRect();
    const centers = items.map((el) => {
        const box = el.getBoundingClientRect();
        return box.top + scrollY + box.height / 2;
    });
    const startX = event.clientX,
        startY = event.clientY;
    let x = startX,
        y = startY,
        to = from,
        frame = 0;
    let ghost: HTMLElement | undefined;
    const controller = new AbortController(),
        options = { signal: controller.signal };
    handle.setPointerCapture(event.pointerId);
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    function paint() {
        if (!ghost) return;
        ghost.style.transform = `translate(${x - startX}px,${y - startY}px)`;
        const middle = rect.top + rect.height / 2 + y - startY + scrollY;
        const next = centers.filter((c, i) => i !== from && middle > c).length;
        if (next === to) return;
        to = next;
        const target = items[to]!.getBoundingClientRect();
        const offset =
            items[to]!.offsetTop - row.offsetTop + (to > from ? target.height - rect.height : 0);
        items.forEach((el, i) => {
            const shift =
                i === from
                    ? offset
                    : i > from && i <= to
                      ? -rect.height
                      : i < from && i >= to
                        ? rect.height
                        : 0;
            el.style.transform = `translateY(${shift}px)`;
        });
    }
    function scroll() {
        if (!valid()) return end();
        const speed = Math.max(
            -16,
            Math.min(16, (y < 60 ? y - 60 : Math.max(0, y - innerHeight + 60)) / 3),
        );
        if (speed) window.scrollBy(0, speed);
        paint();
        frame = requestAnimationFrame(scroll);
    }
    function pointer(e: PointerEvent) {
        if (!valid()) return end();
        x = e.clientX;
        y = e.clientY;
        if (!ghost) {
            if (Math.hypot(x - startX, y - startY) < 5) return;
            const clone = row.cloneNode(true);
            if (!(clone instanceof HTMLElement)) return;
            ghost = clone;
            ghost.removeAttribute("data-priority");
            ghost.inert = true;
            ghost.classList.add("carried");
            Object.assign(ghost.style, {
                top: `${rect.top}px`,
                left: `${rect.left}px`,
                width: `${rect.width}px`,
                height: `${rect.height}px`,
            });
            row.closest(".rule-body")!.append(ghost);
            row.classList.add("slot");
            parent.classList.add("sorting");
            frame = requestAnimationFrame(scroll);
        }
        paint();
    }
    function end(commit = false) {
        controller.abort();
        cancelAnimationFrame(frame);
        if (!ghost) return;
        const positions = items.map((el) => (el === row ? ghost! : el).getBoundingClientRect());
        ghost.remove();
        row.classList.remove("slot");
        parent.classList.remove("sorting");
        items.forEach((el) => el.style.removeProperty("transform"));
        if (commit && valid() && from !== to)
            flushSync(() => move(+row.dataset["priority"]!, +items[to]!.dataset["priority"]!));
        if (!reduced)
            items.forEach((el, i) => {
                const box = el.getBoundingClientRect();
                const dx = positions[i]!.left - box.left,
                    dy = positions[i]!.top - box.top;
                if (dx || dy)
                    el.animate(
                        [{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }],
                        { duration: 180, easing: "ease-out" },
                    );
            });
    }
    handle.addEventListener("pointermove", pointer, options);
    handle.addEventListener("pointerup", () => end(true), options);
    handle.addEventListener("pointercancel", () => end(), options);
    handle.addEventListener("lostpointercapture", () => end(), options);
    window.addEventListener("blur", () => end(), options);
    window.addEventListener("resize", () => end(), options);
    window.addEventListener(
        "keydown",
        (e) => {
            if (e.key === "Escape") end();
        },
        options,
    );
}
