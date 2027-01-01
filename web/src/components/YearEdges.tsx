import { ChevronLeft, ChevronRight } from "@gravity-ui/icons";
import { useLayoutEffect, useRef, type ReactNode } from "react";

import "./yearedges.css";

interface Props {
    year: number;
    years: number[];
    setYear: (year: number) => void;
    children: ReactNode;
}

export default function YearEdges({ year, years, setYear, children }: Props) {
    const frame = useRef<HTMLDivElement>(null);
    const cursor = useRef<number | null>(null);

    useLayoutEffect(() => {
        const root = frame.current!;
        const pane = root.querySelector<HTMLElement>(".year-grid-wrap");
        if (!pane) return;
        function update() {
            const x = cursor.current;
            if (x === null || !pane) return;
            const { left, right } = root.getBoundingClientRect();
            const atStart = pane.scrollLeft <= 1;
            const atEnd = pane.scrollWidth - pane.clientWidth - pane.scrollLeft <= 1;
            // Keep the full button reachable after the narrow trigger fires.
            const nearLeft = x - left <= (root.dataset["edge"] === "left" ? 40 : 28);
            const nearRight = right - x <= (root.dataset["edge"] === "right" ? 40 : 28);
            const edge = atStart && nearLeft ? "left" : atEnd && nearRight ? "right" : "";
            if (root.dataset["edge"] !== edge) root.dataset["edge"] = edge;
        }
        function move(event: PointerEvent) {
            if (event.pointerType === "touch") return;
            cursor.current = event.clientX;
            update();
        }
        function leave() {
            cursor.current = null;
            root.dataset["edge"] = "";
        }
        const observer = new ResizeObserver(update);
        observer.observe(pane);
        root.addEventListener("pointerenter", move);
        root.addEventListener("pointermove", move);
        root.addEventListener("pointerleave", leave);
        pane.addEventListener("scroll", update);
        return () => {
            observer.disconnect();
            root.removeEventListener("pointerenter", move);
            root.removeEventListener("pointermove", move);
            root.removeEventListener("pointerleave", leave);
            pane.removeEventListener("scroll", update);
        };
    }, []);

    const pending = useRef<{ strip: HTMLElement; step: number } | null>(null);
    const sliding = useRef(false);

    useLayoutEffect(() => {
        const slide = pending.current;
        if (!slide) return;
        pending.current = null;
        const { strip, step } = slide;
        const pane = frame.current!.querySelector<HTMLElement>(".year-grid-wrap")!;
        addSnapshot(strip, pane, step);
        const offset = `translateX(${-step * strip.clientWidth}px)`;
        const animation = strip.animate([{ transform: "translateX(0)" }, { transform: offset }], {
            duration: 440,
            easing: "cubic-bezier(.3, 0, .15, 1)",
            fill: "forwards",
        });
        let cleaned = false;
        function cleanup() {
            if (cleaned) return;
            cleaned = true;
            animation.cancel();
            strip.parentElement?.remove();
            sliding.current = false;
        }
        animation.onfinish = cleanup;
        return cleanup;
    }, [year]);

    function navigate(step: number) {
        if (sliding.current) return;
        const root = frame.current!;
        const pane = root.querySelector<HTMLElement>(".year-grid-wrap")!;
        root.dataset["edge"] = "";
        if (
            typeof pane.animate === "function" &&
            !window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ) {
            // Slide both years on one track, leaving the frozen category column in place.
            const viewport = document.createElement("div");
            viewport.className = "year-slide";
            viewport.inert = true;
            viewport.style.left = `${pane.querySelector(".yg-corner")!.getBoundingClientRect().width}px`;
            const strip = document.createElement("div");
            viewport.append(strip);
            root.append(viewport);
            addSnapshot(strip, pane, 0);
            pending.current = { strip, step };
            sliding.current = true;
        }
        pane.scrollLeft = step > 0 ? 0 : pane.scrollWidth;
        setYear(year + step);
    }

    return (
        <div className="year-edges" ref={frame}>
            {children}
            {[-1, 1].map((step) => {
                if (!years.includes(year + step)) return null;
                const Icon = step < 0 ? ChevronLeft : ChevronRight;
                return (
                    <button
                        key={step}
                        type="button"
                        className={`glass year-edge year-edge_${step < 0 ? "left" : "right"}`}
                        aria-label={`Go to ${year + step}`}
                        title={String(year + step)}
                        tabIndex={-1}
                        onClick={() => navigate(step)}
                    >
                        <Icon width={22} height={22} />
                    </button>
                );
            })}
        </div>
    );
}

function addSnapshot(strip: HTMLElement, pane: HTMLElement, position: number) {
    const page = document.createElement("div");
    page.className = "year-slide__page";
    page.style.left = `${position * 100}%`;
    const copy = pane.cloneNode(true);
    if (!(copy instanceof HTMLElement)) return;
    copy.style.width = `${pane.offsetWidth}px`;
    page.append(copy);
    strip.append(page);
    copy.scrollLeft = pane.scrollLeft;
    copy.scrollTop = pane.scrollTop;
}
