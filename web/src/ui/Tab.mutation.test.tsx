import { readFileSync } from "node:fs";
import { expect, it, vi } from "vitest";
import { act, fireEvent, renderUI, screen } from "../test/render.jsx";
import Tab from "./Tab.jsx";
import { TAB_COLLAPSED_KEY, TAB_WIDTH_KEY } from "./tabPersist.js";

const tabStyles = readFileSync("src/ui/tab-stack.css", "utf8");

it("uses a safe button name for a rich title with no strip label", () => {
    const title = <strong>Invoice</strong>;
    const { rerender } = renderUI(
        <Tab title={title} onClose={vi.fn()} defaultCollapsed>
            Details
        </Tab>,
    );
    expect(screen.getByRole("button", { name: "Expand Tab" })).toHaveTextContent("Tab");
    rerender(
        <Tab title={title} strip="" onClose={vi.fn()}>
            Details
        </Tab>,
    );
    expect(screen.getByRole("button", { name: "Expand Tab" })).toHaveTextContent("Invoice");
    rerender(
        <Tab title="Invoice" strip="" onClose={vi.fn()}>
            Details
        </Tab>,
    );
    expect(screen.getByRole("button", { name: "Expand Invoice" })).toHaveTextContent("Invoice");
});

it("requests controlled toggles but only moves the stack when the parent confirms", async () => {
    const onChange = vi.fn();
    const panels = (collapsed: boolean) => (
        <>
            <Tab title="First" onClose={vi.fn()} collapse={{ collapsed, onChange }}>
                Editor
            </Tab>
            <Tab title="Second" onClose={vi.fn()}>
                Preview
            </Tab>
        </>
    );
    const { user, rerender } = renderUI(panels(true));
    const [first, second] = screen.getAllByRole("complementary");
    expect(first!.style.transform).toBe("translateX(-35px)");
    expect(second!.style.transform).toBe("translateX(-1235px)");
    await user.click(screen.getByRole("button", { name: "Expand First" }));
    expect(onChange).toHaveBeenCalledWith(false);
    expect(first!.style.transform).toBe("translateX(-35px)");
    rerender(panels(false));
    expect(second!.style.transform).toBe("translateX(-2400px)");
    expect(second!.style.transitionProperty).toBe("transform");
    await user.click(screen.getByRole("button", { name: "Collapse First" }));
    expect(onChange).toHaveBeenLastCalledWith(true);
    rerender(panels(true));
    expect(second!.style.transform).toBe("translateX(-1235px)");
    expect(localStorage.getItem(TAB_COLLAPSED_KEY)).toBeNull();
});

it("tracks mounted card widths but ignores measurements during collapse", () => {
    const observed = new Map<Element, () => void>();
    vi.stubGlobal(
        "ResizeObserver",
        class {
            constructor(private notify: () => void) {}
            observe(element: Element) {
                observed.set(element, this.notify);
            }
            disconnect() {
                for (const [element, callback] of observed) {
                    if (callback === this.notify) observed.delete(element);
                }
            }
        },
    );
    const { unmount } = renderUI(
        <Tab title="Editor" onClose={vi.fn()}>
            Draft
        </Tab>,
    );
    const panel = screen.getByRole("complementary");
    Object.defineProperty(panel, "offsetWidth", { value: 560 });
    observed.get(panel)?.();
    expect(panel.style.transform).toBe("translateX(-560px)");
    fireEvent.click(screen.getByRole("button", { name: "Collapse Editor" }));
    observed.get(panel)?.();
    expect(panel.style.transform).toBe("translateX(-35px)");
    unmount();
    expect(observed.has(panel)).toBe(false);
});

it("gates pointer input for each slide independently of child transitions", () => {
    vi.useFakeTimers();
    try {
        renderUI(
            <>
                <style>{tabStyles}</style>
                <Tab title="Details" onClose={vi.fn()}>
                    <p>Draft</p>
                </Tab>
            </>,
        );
        const panel = screen.getByRole("complementary");
        const interactive = () => getComputedStyle(panel).pointerEvents !== "none";
        expect(interactive()).toBe(true);
        fireEvent.click(screen.getByRole("button", { name: "Collapse Details" }));
        fireEvent.transitionEnd(screen.getByText("Draft"), { propertyName: "transform" });
        expect(interactive()).toBe(false);
        void act(() => vi.advanceTimersByTime(160));
        fireEvent.transitionEnd(panel, { propertyName: "transform" });
        expect(interactive()).toBe(true);
        fireEvent.click(screen.getByRole("button", { name: "Expand Details" }));
        // The collapse fallback must not unlock an expansion still in progress.
        void act(() => vi.advanceTimersByTime(60));
        expect(interactive()).toBe(false);
        void act(() => vi.advanceTimersByTime(160));
        expect(interactive()).toBe(true);
    } finally {
        vi.useRealTimers();
    }
});

it("ends a captured resize on cancellation, preserving only the clamped width until reset", () => {
    vi.stubGlobal("innerWidth", 1000);
    renderUI(
        <>
            <style>{tabStyles}</style>
            <Tab title="Editor" onClose={vi.fn()} width={60}>
                Draft
            </Tab>
        </>,
    );
    const panel = screen.getByRole("complementary");
    const grip = screen.getByRole("separator");
    const capture = vi.spyOn(grip, "setPointerCapture");
    expect(getComputedStyle(panel).transition).not.toBe("none");
    expect(fireEvent.pointerDown(grip, { pointerId: 7, clientX: 100 })).toBe(false);
    expect(capture).toHaveBeenCalledWith(7);
    expect(getComputedStyle(panel).transition).toBe("none");
    fireEvent.pointerMove(window, { clientX: 1500 });
    fireEvent.pointerCancel(window, { pointerId: 7 });
    expect(getComputedStyle(panel).transition).not.toBe("none");
    expect(document.body.style.userSelect).toBe("");
    expect(localStorage.getItem(TAB_WIDTH_KEY)).toBe('{"Editor":100}');
    fireEvent.pointerMove(window, { clientX: 100 });
    expect(panel.style.getPropertyValue("--ui-tab-w")).toBe("100px");
    fireEvent.doubleClick(grip);
    fireEvent.pointerCancel(window, { pointerId: 8 });
    expect(localStorage.getItem(TAB_WIDTH_KEY)).toBe("{}");
    expect(panel.style.getPropertyValue("--ui-tab-w")).toBe("60vw");
});
