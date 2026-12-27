import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { useNewYearPreference } from "./useNewYearPreference.js";

afterEach(() => {
    localStorage.clear();
});

it("reads an opt-out on the very first render, not after an effect", () => {
    localStorage.setItem("monori.newYearDecorations", "false");
    const renders: unknown[] = [];
    renderHook(() => {
        renders.push(useNewYearPreference()[0]);
    });
    expect(renders[0]).toBe(false);
});

it("defaults to enabled decorations and persists the turn-off", () => {
    const { result } = renderHook(() => useNewYearPreference());
    expect(result.current[0]).toBe(true);
    act(() => result.current[1](false));
    expect(result.current[0]).toBe(false);
    expect(localStorage.getItem("monori.newYearDecorations")).toBe("false");
});
