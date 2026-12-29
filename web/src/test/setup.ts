import { readFileSync } from "node:fs";
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

vi.mock(import("../../mfk/mfk_wasm.js"), async (load) => {
    const binding = await load();
    binding.initSync({ module: readFileSync("mfk/mfk_wasm_bg.wasm") });
    return binding;
});

class MemoryStorage implements Storage {
    private readonly data = new Map<string, string>();

    get length() {
        return this.data.size;
    }

    clear() {
        this.data.clear();
    }

    getItem(key: string) {
        return this.data.get(key) ?? null;
    }

    key(index: number) {
        return [...this.data.keys()][index] ?? null;
    }

    removeItem(key: string) {
        this.data.delete(key);
    }

    setItem(key: string, value: string) {
        this.data.set(key, String(value));
    }
}

Object.defineProperty(window, "localStorage", {
    configurable: true,
    value: new MemoryStorage(),
});

// jsdom implements neither of these, and Mantine/recharts call them on mount:
// without the stubs every dropdown, modal and chart throws before it renders
window.matchMedia = (query) => ({
    matches: false,
    media: query,
    onchange: null,
    // jsdom still types the legacy pair; Mantine calls them on mount
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    addListener: () => {},
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
});

class ResizeObserverStub implements ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
}
window.ResizeObserver = ResizeObserverStub;
class IntersectionObserverStub implements IntersectionObserver {
    readonly root = null;
    readonly rootMargin = "0px";
    readonly scrollMargin = "0px";
    readonly thresholds = [0];
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() {
        return [];
    }
}
window.IntersectionObserver = IntersectionObserverStub;
Object.defineProperty(window, "visualViewport", {
    configurable: true,
    value: {
        width: 1200,
        height: 900,
        offsetLeft: 0,
        offsetTop: 0,
        pageLeft: 0,
        pageTop: 0,
        scale: 1,
        onresize: null,
        onscroll: null,
        addEventListener() {},
        removeEventListener() {},
        dispatchEvent: () => false,
    },
});
function defineMissingMethod(target: object, name: string, value: () => unknown) {
    if (!(name in target)) {
        Object.defineProperty(target, name, { configurable: true, value, writable: true });
    }
}
defineMissingMethod(window.HTMLElement.prototype, "scrollIntoView", () => {});
// Synthetic pointer events do not register active pointers with jsdom.
window.HTMLElement.prototype.hasPointerCapture = () => false;
window.HTMLElement.prototype.releasePointerCapture = () => {};
window.HTMLElement.prototype.setPointerCapture = () => {};
defineMissingMethod(window.HTMLElement.prototype, "animate", () => ({
    cancel: () => {},
    finished: Promise.resolve(),
}));
window.scrollTo = () => {};
// Schedule frames on the test clock so fake timers cannot strand jsdom callbacks.
window.requestAnimationFrame = (callback) =>
    window.setTimeout(() => callback(performance.now()), 16);
window.cancelAnimationFrame = (id) => window.clearTimeout(id);
window.HTMLCanvasElement.prototype.getContext = () => null;
Object.defineProperty(window.document, "fonts", {
    configurable: true,
    value: { addEventListener() {}, removeEventListener() {} },
});

const measuredDimension = (value: string, fallback: number) => {
    const parsed = Number(value.replace("px", ""));
    return parsed === 0 || Number.isNaN(parsed) ? fallback : parsed;
};

// jsdom paints nothing, so every element measures 0×0 — recharts and the
// windowed transaction list both fall back to rendering nothing at that size.
// Give the layout a plausible viewport instead.
Object.defineProperty(window.HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement) {
        return measuredDimension(this.style.height, 900);
    },
});
Object.defineProperty(window.HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement) {
        return measuredDimension(this.style.width, 1200);
    },
});
window.HTMLElement.prototype.getBoundingClientRect = () =>
    DOMRect.fromRect({ x: 0, y: 0, width: 1200, height: 900 });

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    try {
        window.localStorage.clear();
    } catch {
        // Storage may be unavailable or deliberately replaced by a throwing stub.
    }
});
