import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import PageLoader, { LoaderOverlay } from "./PageLoader.jsx";

/**
 * The overlay div lives outside React (index.html mounts it pre-JS); tests
 * recreate the fragment the cover code queries for.
 */
function mountCover(covering: boolean) {
    const cover = document.createElement("div");
    cover.className = covering ? "loader-overlay covering" : "loader-overlay";
    cover.innerHTML = '<div class="mint"></div>';
    document.body.append(cover);
    return cover;
}

beforeEach(() => {
    document.querySelector(".loader-overlay")?.remove();
    // the reveal code settles on animation frames; drive them deterministically
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
});

afterEach(() => {
    vi.useRealTimers();
    document.querySelector(".loader-overlay")?.remove();
});

/** Run `count` animation frames. */
function advanceFrames(count: number) {
    vi.advanceTimersByTime(count * 20);
}

describe("PageLoader", () => {
    it("re-covers the overlay when a fresh loading state starts outside the layout", () => {
        const cover = mountCover(false);
        render(<PageLoader />);
        expect(cover.classList.contains("covering")).toBe(true);
        expect(screen.getByRole("status")).toBeInTheDocument();
    });

    it("holds the cover still while a queued animation is playing", () => {
        const cover = mountCover(true);
        // jsdom has no DOM animations; one pending animation keeps the cover up
        cover.getAnimations = () => [{}] as Animation[];
        const view = render(
            <>
                <PageLoader />
                <LoaderOverlay />
            </>,
        );
        expect(cover.classList.contains("covering")).toBe(true);
        view.unmount();
    });
});

describe("LoaderOverlay", () => {
    it("keeps the cover until the settle frames finish", () => {
        const cover = mountCover(true);
        const pageLoader = render(<PageLoader />);
        render(<LoaderOverlay />);

        // the page loader still owns the cover while it is on screen
        advanceFrames(4);
        expect(cover.classList.contains("covering")).toBe(true);

        pageLoader.unmount();
        advanceFrames(4);
        expect(cover.classList.contains("covering")).toBe(false);
    });

    it("does nothing when no cover was painted", () => {
        expect(document.querySelector(".loader-overlay")).toBeNull();
        const view = render(<LoaderOverlay />);
        advanceFrames(4);
        view.unmount();
        expect(document.querySelector(".loader-overlay")).toBeNull();
    });
});
