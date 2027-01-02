import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { Sidebar } from "../Sidebar.js";
import { act, fireEvent, renderUI, resetStore, screen } from "../test/render.jsx";

function layout(basePath = "") {
    return (
        <MemoryRouter initialEntries={[`${basePath}/budget`]}>
            <Sidebar page="budget" basePath={basePath} />
            <main />
        </MemoryRouter>
    );
}

afterEach(resetStore);

it("exposes Rules in a normal workspace but not in a read-only demo", () => {
    const { rerender } = renderUI(layout());
    expect(screen.getByRole("link", { name: "Rules" })).toHaveAttribute("href", "/rules");
    rerender(layout("/demo"));
    expect(screen.queryByRole("link", { name: "Rules" })).toBeNull();
    expect(screen.getByRole("link", { name: "Budget" })).toHaveAttribute("href", "/demo/budget");
    expect(screen.getByRole("img", { name: /read-only/i })).toBeVisible();
});

it("commits the rail immediately when the measured width does not change", () => {
    const animate = vi.spyOn(HTMLElement.prototype, "animate");
    renderUI(layout());
    const nav = screen.getByRole("navigation");
    expect(nav).toHaveAttribute("data-rail", "false");
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(nav).toHaveAttribute("data-rail", "true");
    expect(localStorage.getItem("sidebar_collapsed")).toBe("1");
    expect(animate).not.toHaveBeenCalled();
});

it("moves content relative to an inset rail and releases both animations after reversal", () => {
    renderUI(layout());
    const nav = screen.getByRole("navigation");
    const main = screen.getByRole("main");
    const bounds = vi.spyOn(nav, "getBoundingClientRect");
    const measure = (from: number, to: number) => {
        bounds.mockReturnValueOnce(new DOMRect(30, 0, from, 900));
        bounds.mockReturnValue(new DOMRect(30, 0, to, 900));
    };
    vi.spyOn(main, "getBoundingClientRect").mockReturnValue(new DOMRect(230, 0, 900, 900));
    const rail = { cancel: vi.fn(), onfinish: null as (() => void) | null };
    const page = { cancel: vi.fn() };
    const move = vi.fn(() => page);
    Object.defineProperty(nav, "animate", { value: () => rail });
    Object.defineProperty(main, "animate", { value: move });

    measure(200, 60);
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(move).toHaveBeenCalledWith(
        [{ transform: "translateX(0px)" }, { transform: "translateX(-140px)" }],
        expect.anything(),
    );
    expect(nav).toHaveAttribute("data-rail", "false");
    measure(120, 200);
    fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(rail.cancel).toHaveBeenCalledOnce();
    expect(page.cancel).toHaveBeenCalledOnce();
    act(() => rail.onfinish!());
    expect(rail.cancel).toHaveBeenCalledTimes(2);
    expect(page.cancel).toHaveBeenCalledTimes(2);
    expect(nav).toHaveAttribute("data-rail", "false");

    measure(200, 60);
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    rail.cancel.mockClear();
    page.cancel.mockClear();
    act(() => rail.onfinish!());
    expect(nav).toHaveAttribute("data-rail", "true");
    expect(rail.cancel).toHaveBeenCalledOnce();
    expect(page.cancel).toHaveBeenCalledOnce();
});
