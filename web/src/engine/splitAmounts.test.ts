import { describe, expect, it } from "vitest";
import { splitPlan } from "./splitAmounts.js";

describe("splitPlan", () => {
    it("derives the sign from an expense transaction", () => {
        expect(splitPlan(-1_000, [500]).signed[0]).toBe(-500);
        expect(splitPlan(-1_000, [-500]).signed[0]).toBe(-500);
    });

    it("derives the sign from an income transaction", () => {
        expect(splitPlan(1_000, [500]).signed[0]).toBe(500);
        expect(splitPlan(1_000, [-500]).signed[0]).toBe(500);
    });

    it("collapses to zero for a zero-amount transaction", () => {
        // Math.sign(0) is 0, so the magnitude drops out entirely — this is the
        // one input where multiplying and dividing by the sign disagree
        expect(splitPlan(0, [500]).signed[0]).toBe(0);
    });
});
