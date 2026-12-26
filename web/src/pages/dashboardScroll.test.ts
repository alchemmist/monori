import { afterEach, expect, it, vi } from "vitest";
import { createDashboardScroll } from "./dashboardScroll.js";

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

function setup() {
    const frames = new Map<number, FrameRequestCallback>();
    let id = 0;
    vi.spyOn(performance, "now").mockReturnValue(100);
    vi.stubGlobal("innerHeight", 800);
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
        frames.set(++id, cb);
        return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (key: number) => frames.delete(key));
    let y = 100;
    vi.spyOn(window, "scrollY", "get").mockImplementation(() => y);
    const scroll = vi.fn(({ top }: ScrollToOptions) => {
        y += top ?? 0;
    });
    vi.stubGlobal("scrollBy", scroll);
    const dispatch = vi.spyOn(document, "dispatchEvent");
    const { onDrag, onDragStop } = createDashboardScroll();
    return {
        scroll,
        frames,
        dispatch,
        onDragStop,
        drag: (event: Event) => onDrag([], null, null, null, event, null),
        tick: (now: number) => {
            expect(frames.size).toBe(1);
            const cb = frames.get(id)!;
            frames.delete(id);
            cb(now);
        },
    };
}

const mouse = (clientY: number) => new MouseEvent("mousemove", { clientY });

it("accumulates subpixel movement, follows the latest pointer and caps long frames", () => {
    const { drag, tick, scroll, dispatch, frames, onDragStop } = setup();
    drag(mouse(36));
    tick(102);
    expect(scroll).not.toHaveBeenCalled();
    tick(110);
    expect(scroll).toHaveBeenLastCalledWith({ top: -1, behavior: "instant" });
    tick(120);
    expect(scroll).toHaveBeenLastCalledWith({ top: -2, behavior: "instant" });
    drag(mouse(820));
    tick(300);
    expect(scroll).toHaveBeenLastCalledWith({ top: 10, behavior: "instant" });
    expect(dispatch).toHaveBeenLastCalledWith(
        expect.objectContaining({ type: "mousemove", clientY: 820 }),
    );
    onDragStop();
    expect(frames.size).toBe(0);
});

it("stops at the edge threshold and ignores cancelled frames and unrelated events", () => {
    const { drag, frames, scroll } = setup();
    drag(new Event("drag"));
    expect(frames.size).toBe(0);
    drag(mouse(71));
    const stale = frames.get(1)!;
    drag(mouse(72));
    expect(frames.size).toBe(0);
    stale(120);
    expect(scroll).not.toHaveBeenCalled();
    expect(frames.size).toBe(0);
    drag(mouse(728));
    expect(frames.size).toBe(0);
});

it("does not keep scrolling or dispatch movement at the end of the document", () => {
    const { drag, tick, frames, scroll, dispatch } = setup();
    scroll.mockImplementation(() => {});
    drag(mouse(800));
    tick(99);
    expect(scroll).not.toHaveBeenCalled();
    tick(119);
    expect(scroll).toHaveBeenCalledWith({ top: 7, behavior: "instant" });
    expect(frames.size).toBe(0);
    expect(dispatch).not.toHaveBeenCalled();
});

it("forwards the active touch and stops when the last finger lifts", () => {
    const { drag, tick, scroll, dispatch, frames } = setup();
    const touch: Touch = {
        identifier: 1,
        target: document.body,
        clientY: 764,
        clientX: 0,
        pageX: 0,
        pageY: 764,
        screenX: 0,
        screenY: 764,
        radiusX: 1,
        radiusY: 1,
        rotationAngle: 0,
        force: 1,
    };
    drag(
        new TouchEvent("touchmove", {
            touches: [touch],
            changedTouches: [touch],
            targetTouches: [touch],
        }),
    );
    tick(120);
    expect(scroll).toHaveBeenCalledWith({ top: 3, behavior: "instant" });
    const event = dispatch.mock.calls[0]?.[0];
    expect(event).toBeInstanceOf(TouchEvent);
    if (event instanceof TouchEvent) expect(event.touches[0]).toBe(touch);
    drag(new TouchEvent("touchend"));
    expect(frames.size).toBe(0);
});
