import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useBudgetTotalPosition } from "./useBudgetTotalPosition.js";

afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
});

it("reads a stored position on the very first render, not after an effect", () => {
    localStorage.setItem("monori.budget.totalPosition", '"left"');
    const renders: unknown[] = [];
    renderHook(() => {
        renders.push(useBudgetTotalPosition()[0]);
    });
    expect(renders[0]).toBe("left");
});

it("defaults to the right-aligned total and persists flips", () => {
    const { result } = renderHook(() => useBudgetTotalPosition());
    expect(result.current[0]).toBe("right");
    act(() => result.current[1]("left"));
    expect(result.current[0]).toBe("left");
    expect(localStorage.getItem("monori.budget.totalPosition")).toBe('"left"');
});
