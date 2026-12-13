import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderUI, screen } from "../test/render.jsx";
import TimeNavigator from "./TimeNavigator.jsx";

const items = [
    { key: "2025-11", value: 5 },
    { key: "2025-12", value: 10 },
    { key: "2026-01", value: 15 },
    { key: "2026-02", value: 8 },
    { key: "2026-03", value: 20 },
];

describe("TimeNavigator", () => {
    beforeEach(() => {
        Object.defineProperty(HTMLElement.prototype, "clientWidth", {
            configurable: true,
            get: () => 1200,
        });
        SVGElement.prototype.setPointerCapture = () => {};
    });
    it("keeps the original span at a fractional rounding boundary", () => {
        Object.defineProperty(HTMLElement.prototype, "clientWidth", {
            configurable: true,
            get: () => 450,
        });
        const history = Array.from({ length: 7 }, (_, i) => ({ key: `2025-0${i + 1}`, value: 1 }));
        const change = vi.fn();
        renderUI(<TimeNavigator items={history} range={[0, 2]} onChange={change} />);
        fireEvent.pointerDown(document.querySelector(".timenav__window")!, {
            pointerId: 1,
            clientX: 0,
        });
        fireEvent.pointerMove(document.querySelector("svg")!, { pointerId: 1, clientX: 225 });
        expect(change).toHaveBeenCalledWith([3, 5]);
    });

    it("draws the history, year marks and selected window", () => {
        renderUI(<TimeNavigator items={items} range={[1, 3]} onChange={vi.fn()} />);
        expect(document.querySelector<HTMLElement>(".timenav__area")!).toHaveAttribute(
            "d",
            expect.stringMatching(/^M 120 32 L 120 .* L 1080 32 Z$/),
        );
        expect(screen.getByText("2026")).toBeInTheDocument();
        const windowRect = document.querySelector<HTMLElement>(".timenav__window")!;
        expect(windowRect).toHaveAttribute("x", "240");
        expect(windowRect).toHaveAttribute("width", "720");
        const [leftHit, rightHit] = document.querySelectorAll(".timenav__handle rect:first-child");
        expect(leftHit).toHaveAttribute("x", "230");
        expect(rightHit).toHaveAttribute("x", "950");
        for (const target of [leftHit, rightHit]) expect(target).toHaveAttribute("width", "20");
        const [before, after] = document.querySelectorAll<HTMLElement>(".timenav__dim");
        expect(before).toHaveAttribute("width", "240");
        expect(after).toHaveAttribute("width", "240");
    });

    it("leaves space to drag a narrow selection between the two edge targets", () => {
        const history = Array.from({ length: 150 }, (_, i) => ({
            key: `${2000 + i}-01`,
            value: 1,
        }));
        renderUI(<TimeNavigator items={history} range={[2, 4]} onChange={vi.fn()} />);
        const [left, right] = document.querySelectorAll(".timenav__handle rect:first-child");
        expect(left).toHaveAttribute("width", "16");
        expect(left).toHaveAttribute("x", "8");
        expect(right).toHaveAttribute("x", "32");
    });

    it("allows a short window to grow without creating months outside history", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 2]} onChange={onChange} />);
        const right = document.querySelectorAll(".timenav__handle")[1]!;
        const svg = document.querySelector("svg")!;
        fireEvent.pointerDown(right, { pointerId: 1, clientX: 720 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 500 });
        expect(onChange).not.toHaveBeenCalled();
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 2400 });
        expect(onChange).toHaveBeenLastCalledWith([1, 4]);
    });

    it("moves and resizes the range through pointer gestures", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 3]} onChange={onChange} />);
        const svg = document.querySelector<HTMLElement>("svg")!;
        const windowRect = document.querySelector<HTMLElement>(".timenav__window")!;
        fireEvent.pointerDown(windowRect, { pointerId: 1, clientX: 100 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 350 });
        expect(onChange).toHaveBeenLastCalledWith([2, 4]);
        fireEvent.pointerUp(svg, { pointerId: 1 });
        onChange.mockClear();
        fireEvent.pointerDown(document.querySelectorAll<HTMLElement>(".timenav__handle")[0]!, {
            pointerId: 2,
            clientX: 300,
        });
        fireEvent.pointerMove(svg, { pointerId: 2, clientX: 700 });
        expect(onChange).not.toHaveBeenCalled();
    });

    it("tracks fractional motion without updating the chart inside a month", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 3]} onChange={onChange} />);
        const svg = document.querySelector("svg")!;
        const rect = document.querySelector(".timenav__window")!;
        fireEvent.pointerDown(rect, { pointerId: 1, clientX: 300 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 360 });
        expect(rect).toHaveAttribute("x", "300");
        expect(onChange).not.toHaveBeenCalled();
        fireEvent.pointerCancel(svg, { pointerId: 1 });
        expect(rect).toHaveAttribute("x", "240");
    });

    it("centres the window when clicking the overview track", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[0, 2]} onChange={onChange} />);
        fireEvent.pointerDown(document.querySelector<HTMLElement>("svg")!, {
            pointerId: 1,
            clientX: 1100,
        });
        expect(onChange).toHaveBeenCalledWith([2, 4]);
    });

    it("clamps a moved window to both ends while preserving its inclusive span", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 3]} onChange={onChange} />);
        const svg = document.querySelector<HTMLElement>("svg")!;
        const windowRect = document.querySelector<HTMLElement>(".timenav__window")!;

        fireEvent.pointerDown(windowRect, { pointerId: 1, clientX: 500 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: -500 });
        expect(onChange).toHaveBeenLastCalledWith([0, 2]);
        fireEvent.pointerUp(svg, { pointerId: 1 });

        fireEvent.pointerDown(windowRect, { pointerId: 2, clientX: 500 });
        fireEvent.pointerMove(svg, { pointerId: 2, clientX: 1500 });
        expect(onChange).toHaveBeenLastCalledWith([2, 4]);
    });

    it("does not let either resize handle shrink the window below three months", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 3]} onChange={onChange} />);
        const svg = document.querySelector<HTMLElement>("svg")!;
        const [left, right] = document.querySelectorAll<HTMLElement>(".timenav__handle");

        fireEvent.pointerDown(left!, { pointerId: 1, clientX: 100 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 1000 });
        expect(onChange).not.toHaveBeenCalled();
        fireEvent.pointerUp(svg, { pointerId: 1 });

        fireEvent.pointerDown(right!, { pointerId: 2, clientX: 800 });
        fireEvent.pointerMove(svg, { pointerId: 2, clientX: -100 });
        expect(onChange).not.toHaveBeenCalled();
    });

    it("resizes each edge by whole months and keeps the opposite edge fixed", () => {
        const onChange = vi.fn();
        renderUI(<TimeNavigator items={items} range={[1, 4]} onChange={onChange} />);
        const svg = document.querySelector<HTMLElement>("svg")!;
        const [left, right] = document.querySelectorAll<HTMLElement>(".timenav__handle");

        fireEvent.pointerDown(left!, { pointerId: 1, clientX: 300 });
        fireEvent.pointerMove(svg, { pointerId: 1, clientX: 540 });
        expect(onChange).toHaveBeenLastCalledWith([2, 4]);
        fireEvent.pointerUp(svg, { pointerId: 1 });

        fireEvent.pointerDown(right!, { pointerId: 2, clientX: 900 });
        fireEvent.pointerMove(svg, { pointerId: 2, clientX: 660 });
        expect(onChange).toHaveBeenLastCalledWith([1, 3]);
    });

    it("does not render an SVG for an empty history", () => {
        renderUI(<TimeNavigator items={[]} range={[0, 0]} onChange={vi.fn()} />);
        expect(document.querySelector<HTMLElement>("svg")!).not.toBeInTheDocument();
    });
});
