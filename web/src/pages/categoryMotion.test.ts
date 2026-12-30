import { afterEach, expect, it, vi } from "vitest";
import { createCategoryMotion } from "./categoryMotion.js";

afterEach(() => {
    vi.unstubAllGlobals();
});

function item(board: HTMLElement, kind: string, id: string) {
    const node = document.createElement("div");
    node.className = `kb-${kind}`;
    node.setAttribute(kind === "card" ? "data-id" : "data-gid", id);
    board.append(node);
    const animation = { cancel: vi.fn(), onfinish: null as (() => void) | null };
    const animate = vi.fn(() => animation);
    const bounds = { left: 20, top: 40 };
    Object.assign(node, { animate, getBoundingClientRect: () => bounds });
    return { node, animate, animation, bounds };
}

it.each(["card", "col"] as const)(
    "animates only displaced %s neighbours and cancels unfinished motion",
    (kind) => {
        const board = document.createElement("div");
        const update = createCategoryMotion();
        const moving = item(board, kind, "1");
        const other = item(board, kind === "card" ? "col" : "card", "1");
        const ghost = item(board, kind, "2");
        const unkeyed = item(board, kind, "");
        const still = item(board, kind, "3");
        update(board);
        vi.stubGlobal("scrollY", 5);
        board.scrollLeft = 7;
        for (const entry of [moving, other, ghost, unkeyed])
            Object.assign(entry.bounds, { left: 50, top: 60 });
        Object.assign(still.bounds, { left: 13, top: 35 });
        ghost.node.classList.add(`kb-${kind}_ghost`);
        const added = item(board, kind, "4");
        update(board, kind);
        for (const entry of [other, ghost, still, unkeyed, added])
            expect(entry.animate).not.toHaveBeenCalled();
        const vertical = kind === "card";
        expect(moving.animate).toHaveBeenCalledExactlyOnceWith(
            [
                { transform: vertical ? "translateY(-25px)" : "translateX(-37px)" },
                { transform: vertical ? "translateY(0)" : "translateX(0)" },
            ],
            { duration: vertical ? 150 : 170, easing: "ease" },
        );
        update(board, kind);
        expect(moving.animation.cancel).toHaveBeenCalledOnce();
        expect(moving.animate).toHaveBeenCalledOnce();
        Object.assign(moving.bounds, { left: 20, top: 40 });
        update(board, kind);
        expect(moving.animate).toHaveBeenCalledTimes(2);
        moving.animation.onfinish!();
        update(board);
        expect(moving.animation.cancel).toHaveBeenCalledOnce();
    },
);
