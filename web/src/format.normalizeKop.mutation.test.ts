import { describe, expect, it } from "vitest";
import { normalizeKop } from "./format.js";

describe("normalizeKop non-finite guard", () => {
    it("leaves NaN and Infinity untouched instead of clamping them to zero", () => {
        // The sub-ruble clamp (`Math.abs(kop) < 100 ? 0`) must be gated behind the
        // finite check. Without it, a corrupt upstream value collapses to 0 and the
        // mistake disappears from the ledger instead of staying visible.
        expect(Number.isNaN(normalizeKop(Number.NaN))).toBe(true);
        expect(normalizeKop(Number.POSITIVE_INFINITY)).toBe(Number.POSITIVE_INFINITY);
        expect(normalizeKop(Number.NEGATIVE_INFINITY)).toBe(Number.NEGATIVE_INFINITY);
    });

    it("still passes null through and still clamps a real sub-ruble amount", () => {
        // Boundary companions so the new assertions pin the guard, not a broad
        // rewrite of the function.
        expect(normalizeKop(null)).toBeNull();
        expect(normalizeKop(99)).toBe(0);
        expect(normalizeKop(-99)).toBe(0);
        expect(normalizeKop(100)).toBe(100);
    });
});
