import { afterEach, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";
import { renderUI } from "../test/render.jsx";
import { NewYear } from "./NewYear.jsx";

afterEach(() => {
    vi.useRealTimers();
});

it.each([
    [11, 19, true],
    [0, 10, false],
] as const)("updates at midnight after month %i day %i", (month, day, active) => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, month, day, 23, 59, 59));
    const { container } = renderUI(<NewYear />);
    const visible = () => !!container.querySelector('.winter-snow[aria-hidden="true"]');
    expect(visible()).toBe(!active);
    act(() => {
        vi.advanceTimersByTime(1000);
    });
    expect(visible()).toBe(active);
});
