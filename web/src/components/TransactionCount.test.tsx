import { act, render, screen } from "../test/render.jsx";
import { afterEach, expect, it, vi } from "vitest";
import TransactionCount from "./TransactionCount.jsx";

function badge(count: number, loaded: number | null, rows = count) {
    return (
        <TransactionCount
            count={count}
            rows={rows}
            progress={loaded === null ? null : { loaded, total: 7403 }}
            live={false}
            message={null}
        >
            {null}
        </TransactionCount>
    );
}
afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
});
it("advances filtered counts and the arc between confirmed pages, including the last one", async () => {
    vi.useFakeTimers();
    const { rerender, container } = render(badge(78, 100, 100));
    const arc = container.querySelector(".progress-ring__value")!;
    const offset = () => Number(arc.getAttribute("stroke-dashoffset"));
    const start = offset();
    rerender(badge(4302, 5100, 5100));
    await act(() => vi.advanceTimersByTime(160));
    const middle = Number(container.textContent.split(" ")[0]);
    expect(middle).toBeGreaterThan(78);
    expect(middle).toBeLessThan(4302);
    expect(offset()).toBeLessThan(start);
    const partial = offset();
    rerender(badge(7403, null));
    await act(() => vi.advanceTimersByTime(160));
    expect(offset()).toBeLessThan(partial);
    expect(screen.getByRole("status")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTime(400));
    expect(screen.getByText("7403 transactions")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
    rerender(badge(12, null, 7403));
    expect(screen.getByText("12 transactions")).toBeInTheDocument();
});
it("respects reduced motion and immediately reflects a changed filter", () => {
    const { rerender } = render(badge(78, 100, 100));
    rerender(badge(5, 100, 100));
    expect(screen.getByText("5 transactions")).toBeInTheDocument();
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    vi.spyOn(window, "matchMedia").mockReturnValue(Object.assign(media, { matches: true }));
    rerender(badge(7403, null));
    expect(screen.getByText("7403 transactions")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
});
