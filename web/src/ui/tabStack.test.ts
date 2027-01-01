import { afterEach, describe, expect, it } from "vitest";
import {
    TAB_STRIP_WIDTH,
    TAB_WIDTH,
    computeOffset,
    offsetOf,
    registerTab,
    syncTabOrder,
    resizeTab,
    unregisterTab,
} from "./tabStack.js";

const mounted: string[] = [];

function mount(id: string, width = TAB_WIDTH) {
    registerTab(id, width);
    mounted.push(id);
}

afterEach(() => {
    // the registry is module state and outlives the test file's cases
    while (mounted.length) unregisterTab(mounted.pop()!);
});

it("reorders mounted cards without discarding their widths", () => {
    const host = document.createElement("div");
    const a = document.createElement("aside");
    const b = document.createElement("aside");
    host.append(a, b);
    registerTab("a", 100, a);
    registerTab("b", 35, b);
    mounted.push("a", "b");
    host.prepend(b);
    syncTabOrder();
    expect(offsetOf("a")).toBe(35);
    expect(b.style.transform).toBe("translateX(-35px)");
});
describe("computeOffset", () => {
    it("puts the first tab at the edge and pushes later ones left", () => {
        const tabs = [
            { id: "a", width: TAB_WIDTH },
            { id: "b", width: TAB_WIDTH },
            { id: "c", width: TAB_WIDTH },
        ];
        expect(computeOffset(tabs, "a")).toBe(0);
        expect(computeOffset(tabs, "b")).toBe(TAB_WIDTH);
        expect(computeOffset(tabs, "c")).toBe(TAB_WIDTH * 2);
    });

    it("reflows when an earlier tab collapses to its strip", () => {
        const tabs = [
            { id: "a", width: TAB_STRIP_WIDTH },
            { id: "b", width: TAB_WIDTH },
        ];
        expect(computeOffset(tabs, "b")).toBe(TAB_STRIP_WIDTH);
    });

    it("is zero for an unknown or first tab", () => {
        expect(computeOffset([], "x")).toBe(0);
    });

    it("handles mixed widths correctly", () => {
        const tabs = [
            { id: "a", width: 100 },
            { id: "b", width: 200 },
            { id: "c", width: 150 },
        ];
        expect(computeOffset(tabs, "a")).toBe(0);
        expect(computeOffset(tabs, "b")).toBe(100);
        expect(computeOffset(tabs, "c")).toBe(300);
    });

    it("returns correct offset for the last tab", () => {
        const tabs = [
            { id: "a", width: 50 },
            { id: "b", width: 60 },
            { id: "c", width: 70 },
        ];
        expect(computeOffset(tabs, "c")).toBe(110);
    });
});

describe("tab registry", () => {
    it("stacks tabs leftwards in mount order", () => {
        mount("a");
        mount("b");
        expect(offsetOf("a")).toBe(0);
        expect(offsetOf("b")).toBe(TAB_WIDTH);
    });

    it("returns the stack's total width for a tab that was never registered", () => {
        mount("a");
        expect(offsetOf("ghost")).toBe(TAB_WIDTH);
    });

    it("reflows the stack when a tab is resized", () => {
        mount("a");
        mount("b");
        resizeTab("a", TAB_STRIP_WIDTH);
        expect(offsetOf("b")).toBe(TAB_STRIP_WIDTH);
    });

    it("ignores a resize aimed at an unknown tab", () => {
        mount("a");
        mount("b");
        resizeTab("nope", 10);
        expect(offsetOf("b")).toBe(TAB_WIDTH);
    });

    it("closes the gap when a tab in the middle unregisters", () => {
        mount("a");
        mount("b");
        mount("c");
        unregisterTab("a");
        mounted.splice(mounted.indexOf("a"), 1);
        expect(offsetOf("b")).toBe(0);
        expect(offsetOf("c")).toBe(TAB_WIDTH);
    });

    it("closes the gap when the first tab unregisters", () => {
        mount("a");
        mount("b");
        unregisterTab("a");
        mounted.splice(0, 1);
        expect(offsetOf("b")).toBe(0);
    });

    it("closes the gap when the last tab unregisters", () => {
        mount("a");
        mount("b");
        mount("c");
        unregisterTab("c");
        mounted.pop();
        expect(offsetOf("a")).toBe(0);
        expect(offsetOf("b")).toBe(TAB_WIDTH);
    });

    it("moves only the affected suffix in one transition and snaps on manual resize", () => {
        const cards = Array.from({ length: 7 }, () => document.createElement("aside"));
        cards.forEach((card, i) => {
            registerTab(String(i), 35, card);
            mounted.push(String(i));
        });
        resizeTab("3", 635, true);
        cards.forEach((card, i) => {
            expect(card.style.transform).toBe(
                `translateX(-${35 * (i + 1) + (i >= 3 ? 600 : 0)}px)`,
            );
            expect(card.style.transitionProperty).toBe(i >= 3 ? "transform" : "none");
        });
        resizeTab("3", 600);
        expect(cards[6]!.style.transitionProperty).toBe("none");
    });
});

it("layers the rightmost card above its neighbors and snaps on reorder and close", () => {
    const host = document.createElement("div");
    const cards = ["a", "b", "c"].map((id) => {
        const card = document.createElement("aside");
        host.append(card);
        registerTab(id, 100, card);
        mounted.push(id);
        return card;
    });
    const layers = () => cards.map((card) => card.style.zIndex);
    expect(layers()).toEqual(["123", "122", "121"]);
    resizeTab("a", 35, true);
    resizeTab("a", 35); // A duplicate measurement should not interrupt the slide.
    syncTabOrder();
    expect(cards[1]!.style.transitionProperty).toBe("transform");

    host.insertBefore(cards[2]!, cards[1]!);
    syncTabOrder();
    expect(layers()).toEqual(["123", "121", "122"]);
    expect(cards[1]!.style.transitionProperty).toBe("none");
    expect(offsetOf("b")).toBe(135);
    unregisterTab("missing");
    expect(offsetOf("missing")).toBe(235);
    unregisterTab("c");
    expect(cards[1]!.style.zIndex).toBe("121");
    expect(cards[0]!.style.zIndex).toBe("122");
    expect(cards[1]!.style.transitionProperty).toBe("none");
    expect(offsetOf("b")).toBe(35);
});

it("keeps registry order when either neighbor has no DOM position", () => {
    mount("a", 100);
    registerTab("b", 200, document.createElement("aside"));
    mounted.push("b");
    mount("c", 300);
    syncTabOrder();
    expect(offsetOf("b")).toBe(100);
    expect(offsetOf("c")).toBe(300);
});
