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
    fireEvent.pointerMove(frame, { clientX: 980, clientY: 5 });
    expect(frame).toHaveAttribute("data-edge", "");
    pane.scrollLeft = 1600;
    fireEvent.scroll(pane);
    expect(frame).toHaveAttribute("data-edge", "right");
    fireEvent.click(screen.getByTitle("2027"));
    expect(setYear).toHaveBeenCalledWith(2027);
    expect(pane.scrollLeft).toBe(0);
});
