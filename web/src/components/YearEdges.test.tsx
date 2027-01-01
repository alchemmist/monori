import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import YearEdges from "./YearEdges.jsx";

it("only reveals an available year at the matching scroll boundary, regardless of pointer height", () => {
    const setYear = vi.fn();
    vi.spyOn(window, "matchMedia").mockReturnValue(
        Object.assign(window.matchMedia(""), { matches: true }),
    );
    const { container } = render(
        <YearEdges year={2026} years={[2025, 2026, 2027]} setYear={setYear}>
            <div className="year-grid-wrap" role="region" />
        </YearEdges>,
    );
    const frame = container.firstElementChild!;
    const pane = screen.getByRole("region");
    vi.spyOn(frame, "getBoundingClientRect").mockReturnValue(new DOMRect(200, 0, 800, 600));
    Object.defineProperties(pane, { scrollWidth: { value: 2400 }, clientWidth: { value: 800 } });
    fireEvent.pointerMove(frame, { clientX: 229, clientY: 590 });
    expect(frame).toHaveAttribute("data-edge", "");
    fireEvent.pointerMove(frame, { clientX: 228, clientY: 590 });
    expect(frame).toHaveAttribute("data-edge", "left");
    fireEvent.pointerLeave(frame);
    expect(frame).toHaveAttribute("data-edge", "");
    fireEvent.pointerMove(frame, { clientX: 980, clientY: 5 });
    expect(frame).toHaveAttribute("data-edge", "");
    pane.scrollLeft = 1600;
    fireEvent.scroll(pane);
    expect(frame).toHaveAttribute("data-edge", "right");
    fireEvent.click(screen.getByTitle("2027"));
    expect(setYear).toHaveBeenCalledWith(2027);
    expect(pane.scrollLeft).toBe(0);
});

it("slides forward one year at a time", () => checkSlide(1));
it("slides backward one year at a time", () => checkSlide(-1));

function checkSlide(step: number) {
    const animation = document.body.animate([]);
    const animate = vi.spyOn(HTMLElement.prototype, "animate").mockReturnValue(animation);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(800);
    const setYear = vi.fn();
    const grid = (year: number) => (
        <YearEdges year={year} years={[2025, 2026, 2027]} setYear={setYear}>
            <div className="year-grid-wrap" role="region">
                <div className="yg-corner" />
                {year}
            </div>
        </YearEdges>
    );
    const { container, rerender } = render(grid(2026));
    const pane = screen.getByRole("region");
    Object.defineProperty(pane, "scrollWidth", { value: 2400 });
    pane.scrollLeft = step > 0 ? 1600 : 0;
    const target = 2026 + step;
    const arrow = screen.getByTitle(String(target));
    expect(arrow.tabIndex).toBe(0);
    fireEvent.click(arrow);
    expect(setYear).toHaveBeenCalledWith(target);
    rerender(grid(target));
    const pages = container.querySelectorAll(".year-slide__page");
    expect(pages[0]).toHaveTextContent("2026");
    expect(pages[1]).toHaveTextContent(String(target));
    expect(pages[1]).toHaveStyle({ left: `${step * 100}%` });
    expect(pane.scrollLeft).toBe(step > 0 ? 0 : 2400);
    expect(animate.mock.calls[0]![0]).toEqual([
        { transform: "translateX(0)" },
        { transform: `translateX(${-step * 800}px)` },
    ]);
    const back = screen.getByTitle("2026");
    fireEvent.click(back);
    expect(setYear).toHaveBeenCalledTimes(1);
    animation.onfinish?.call(
        animation,
        Object.assign(new Event("finish"), { currentTime: 440, timelineTime: 440 }),
    );
    expect(container.querySelector(".year-slide")).toBeNull();
    fireEvent.click(back);
    expect(setYear).toHaveBeenLastCalledWith(2026);
    rerender(grid(2026));
    fireEvent.click(screen.getByTitle(String(target)));
    expect(setYear).toHaveBeenCalledTimes(2);
}
