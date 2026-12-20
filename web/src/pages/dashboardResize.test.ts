import { describe, expect, it } from "vitest";
import { createResizeBehavior, resizeLayout } from "./dashboardResize.js";

const active = { i: "a", x: 0, y: 0, w: 3, h: 2 };
const neighbor = { ...active, i: "b", x: 3 };
const blocker = { ...active, i: "c", x: 8 };

describe("dashboard resize", () => {
    it.each([false, true])("uses the gap before dropping a neighbor (mirrored: %s)", (mirror) => {
        const orient = (item: typeof active) =>
            mirror ? { ...item, x: 12 - item.x - item.w } : item;
        const start = [active, neighbor, blocker].map(orient);
        for (const [w, x, y] of [
            [4, 4, 0],
            [5, 5, 0],
            [6, 5, 2],
            [4, 4, 0],
        ] as const) {
            const resized = orient({ ...active, w });
            expect(resizeLayout(start, orient(active), resized, 12)).toMatchObject([
                resized,
                orient({ ...neighbor, x, y }),
                orient(blocker),
            ]);
        }
    });
    it("stops at the grid edge and ignores blockers in unrelated rows", () => {
        const below = { ...blocker, y: 2 };
        const start = [active, neighbor, below];
        expect(resizeLayout(start, active, { ...active, w: 9 }, 12)[1]).toMatchObject({
            x: 9,
            y: 0,
        });
        expect(resizeLayout(start, active, { ...active, w: 10 }, 12)[1]).toMatchObject({
            x: 9,
            y: 2,
        });
    });
    it("does not push a lower card sideways during vertical growth", () => {
        const below = { ...neighbor, x: 0, y: 2 };
        expect(resizeLayout([active, below], active, { ...active, h: 3 }, 12)[1]).toMatchObject({
            x: 0,
            y: 3,
        });
    });
});

it("uses horizontal displacement only during a resize gesture", () => {
    const behavior = createResizeBehavior();
    const start = [active, neighbor];
    const next = { ...active, w: 5 };
    const layout = [next, neighbor];
    const event = new Event("resize");
    behavior.onResizeStart(start, active, active, null, event, null);
    behavior.onResize(layout, active, next, null, event, null);
    expect(behavior.compactor.compact(layout, 12)[1]).toMatchObject({ x: 5, y: 0 });
    behavior.onResizeStart(start, active, active, null, event, null);
    expect(behavior.compactor.compact(layout, 12)[1]).toMatchObject({ x: 3, y: 2 });
    behavior.onResize(layout, active, next, null, event, null);
    behavior.onResizeStop(layout, active, next, null, event, null);
    expect(behavior.compactor.compact(layout, 12)[1]).toMatchObject({ x: 3, y: 2 });
});

it("keeps every card in a completely blocked row when expanding across all columns", () => {
    const row = [active, neighbor, { ...blocker, x: 6 }, { ...blocker, i: "d", x: 9 }];
    const expanded = { ...active, w: 12 };
    expect(resizeLayout(row, active, expanded, 12)).toMatchObject([
        expanded,
        ...row.slice(1).map((item) => ({ ...item, y: 2 })),
    ]);
});
