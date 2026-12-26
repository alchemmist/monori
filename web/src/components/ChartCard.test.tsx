import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ChartCard, { ChartBoundary, observeChartWidth } from "./ChartCard.jsx";
import { renderUI, screen } from "../test/render.jsx";
import { act } from "react";

beforeEach(() => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
    vi.restoreAllMocks();
});

describe("ChartCard", () => {
    it("leaves charts responsive without an intersection observer", () => {
        vi.stubGlobal("IntersectionObserver", undefined);
        try {
            expect(observeChartWidth(document.createElement("div"))).toBeUndefined();
        } finally {
            vi.unstubAllGlobals();
        }
    });

    it("holds an offscreen chart at its last width until it returns", () => {
        const body = document.createElement("div");
        const disconnect = vi.fn();
        type Entry = { isIntersecting: boolean; boundingClientRect: DOMRect };
        const observe = vi.fn();
        const listeners: Array<(entries: Entry[]) => void> = [];
        vi.stubGlobal(
            "IntersectionObserver",
            class {
                constructor(callback: (entries: Entry[]) => void) {
                    listeners.push(callback);
                }
                observe = observe;
                disconnect = disconnect;
            },
        );
        try {
            const release = observeChartWidth(body);
            expect(observe).toHaveBeenCalledWith(body);
            const change = listeners[0]!;
            change([]);
            expect(body).not.toHaveClass("chart-card__body_parked");
            const boundingClientRect = new DOMRect(0, 0, 548, 280);
            change([{ isIntersecting: false, boundingClientRect }]);
            expect(body).toHaveClass("chart-card__body_parked");
            expect(body.style.getPropertyValue("--parked-width")).toBe("548px");
            change([{ isIntersecting: true, boundingClientRect }]);
            expect(body).not.toHaveClass("chart-card__body_parked");
            expect(body.style.getPropertyValue("--parked-width")).toBe("");
            release?.();
            expect(disconnect).toHaveBeenCalledOnce();
        } finally {
            vi.unstubAllGlobals();
        }
    });

    it("frames its title, controls and chart body", () => {
        const { container } = renderUI(
            <ChartCard title="Spending" controls={<button>Filter</button>}>
                Chart body
            </ChartCard>,
        );
        const card = container.querySelector<HTMLElement>(".chart-card")!;
        expect(card).toHaveClass("card");
        expect(
            screen.getByText("Spending").closest<HTMLElement>(".chart-card__head")!,
        ).toBeInTheDocument();
        expect(
            screen
                .getByRole("button", { name: "Filter" })
                .closest<HTMLElement>(".chart-card__head")!,
        ).toBe(card.querySelector<HTMLElement>(".chart-card__head")!);
        expect(
            screen.getByText("Chart body").closest<HTMLElement>(".chart-card__body")!,
        ).toBeInTheDocument();
    });

    it("takes the wide and tall modifiers only when asked to", () => {
        const plain = renderUI(<ChartCard title="Plain">Body</ChartCard>);
        expect(plain.container.querySelector<HTMLElement>(".chart-card")!).not.toHaveClass(
            "chart-card_wide",
        );
        expect(plain.container.querySelector<HTMLElement>(".chart-card__body")!).not.toHaveClass(
            "chart-card__body_tall",
        );
        plain.unmount();

        const { container } = renderUI(
            <ChartCard title="Big" wide tall>
                Body
            </ChartCard>,
        );
        expect(container.querySelector<HTMLElement>(".chart-card")!).toHaveClass("chart-card_wide");
        expect(container.querySelector<HTMLElement>(".chart-card__body")!).toHaveClass(
            "chart-card__body_tall",
        );
    });

    it("catches a throwing chart without taking the surrounding card down", () => {
        const Boom = () => {
            throw new Error("bad series");
        };
        const { container } = renderUI(
            <ChartCard title="Spending">
                <Boom />
            </ChartCard>,
        );
        expect(screen.getByText("Spending")).toBeInTheDocument();
        expect(screen.getByText("No data for this chart")).toBeInTheDocument();
        expect(container.querySelector<HTMLElement>(".chart-card__body")!).toBeInTheDocument();
    });
});

describe("ChartBoundary", () => {
    it("renders children when no error", () => {
        renderUI(
            <ChartBoundary>
                <div>Chart Content</div>
            </ChartBoundary>,
        );
        expect(screen.getByText("Chart Content")).toBeInTheDocument();
    });

    it("displays fallback message when error occurs in child", () => {
        const ThrowingComponent = () => {
            throw new Error("Chart render error");
        };

        renderUI(
            <ChartBoundary>
                <ThrowingComponent />
            </ChartBoundary>,
        );

        expect(screen.getByText("No data for this chart")).toBeInTheDocument();
    });

    it("recovers from error when children change", () => {
        const { rerender } = renderUI(
            <ChartBoundary>
                <div>First Content</div>
            </ChartBoundary>,
        );

        expect(screen.getByText("First Content")).toBeInTheDocument();

        rerender(
            <ChartBoundary>
                <div>Second Content</div>
            </ChartBoundary>,
        );

        expect(screen.queryByText("No data for this chart")).not.toBeInTheDocument();
        expect(screen.getByText("Second Content")).toBeInTheDocument();
    });

    it("greys out the fallback message", () => {
        const ThrowingComponent = () => {
            throw new Error("Chart render error");
        };

        renderUI(
            <ChartBoundary>
                <ThrowingComponent />
            </ChartBoundary>,
        );

        const fallback = screen.getByText("No data for this chart");
        expect(fallback).toHaveStyle({ display: "grid" });
        expect(fallback.style.color).toBe("var(--m-text-faint)");
    });

    it("resets error state on props change", () => {
        let shouldThrow = true;
        const ConditionalComponent = () => {
            if (shouldThrow) throw new Error("error");
            return <div>Success</div>;
        };

        const { rerender } = renderUI(
            <ChartBoundary>
                <ConditionalComponent />
            </ChartBoundary>,
        );

        expect(screen.getByText("No data for this chart")).toBeInTheDocument();

        shouldThrow = false;
        rerender(
            <ChartBoundary>
                <ConditionalComponent />
            </ChartBoundary>,
        );

        expect(screen.getByText("Success")).toBeInTheDocument();
        expect(screen.queryByText("No data for this chart")).not.toBeInTheDocument();
    });
});

describe("ChartBoundary cover staging", () => {
    let cover: HTMLElement;

    beforeEach(() => {
        cover = document.createElement("div");
        cover.className = "loader-overlay covering";
        document.body.append(cover);
        // the staging queue only ever advances on animation frames
        vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
    });

    afterEach(() => {
        vi.useRealTimers();
        cover.remove();
    });

    /** Run `count` animation frames through the staging queue. */
    function advanceFrames(count: number) {
        act(() => {
            vi.advanceTimersByTime(count * 20);
        });
    }

    it("holds charts back while the cover is up and mounts one per frame", async () => {
        const first = renderUI(
            <ChartBoundary>
                <div>First Chart</div>
            </ChartBoundary>,
        );
        const second = renderUI(
            <ChartBoundary>
                <div>Second Chart</div>
            </ChartBoundary>,
        );

        // the cover is up: nothing mounts yet
        expect(screen.queryByText("First Chart")).not.toBeInTheDocument();
        expect(screen.queryByText("Second Chart")).not.toBeInTheDocument();

        advanceFrames(1);
        expect(screen.getByText("First Chart")).toBeInTheDocument();
        expect(screen.queryByText("Second Chart")).not.toBeInTheDocument();

        advanceFrames(1);
        expect(screen.getByText("Second Chart")).toBeInTheDocument();
        first.unmount();
        second.unmount();
    });

    it("stages new charts on in-app navigation after the initial cover has cleared", () => {
        cover.classList.remove("covering");
        renderUI(
            <ChartBoundary>
                <div>New Chart</div>
            </ChartBoundary>,
        );
        expect(screen.queryByText("New Chart")).not.toBeInTheDocument();
        advanceFrames(1);
        expect(screen.getByText("New Chart")).toBeInTheDocument();
    });

    it("mounts immediately when no cover was painted", () => {
        cover.remove();
        renderUI(
            <ChartBoundary>
                <div>Uncovered Chart</div>
            </ChartBoundary>,
        );
        expect(screen.getByText("Uncovered Chart")).toBeInTheDocument();
    });

    it("cancels the pending frame when the last staged chart unmounts", async () => {
        renderUI(
            <ChartBoundary>
                <div>Staying Chart</div>
            </ChartBoundary>,
        );
        const leaving = renderUI(
            <ChartBoundary>
                <div>Leaving Chart</div>
            </ChartBoundary>,
        );

        advanceFrames(1);
        expect(screen.getByText("Staying Chart")).toBeInTheDocument();
        leaving.unmount();

        advanceFrames(1);
        expect(screen.queryByText("Leaving Chart")).not.toBeInTheDocument();
        expect(screen.getByText("Staying Chart")).toBeInTheDocument();
    });
});
