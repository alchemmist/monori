import { describe, expect, it } from "vitest";
import { allocation, splitPlan } from "./splitAmounts.js";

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

describe("split review", () => {
    it("balances a mixed-sign input against the debit", () => {
        const plan = splitPlan(-101, [50, -51]);
        expect(plan.signed).toEqual([-50, -51]);
        expect(plan.remainder).toBe(0);
        expect(plan.valid).toBe(true);
    });

    it("blocks a credit with a missing cent", () => {
        const plan = splitPlan(101, [50, 50]);
        expect(plan.remainder).toBe(1);
        expect(plan.valid).toBe(false);
    });

    it("reports an overallocated expense without rescaling its parts", () => {
        const plan = splitPlan(-100, [60, 41]);
        expect(plan.signed).toEqual([-60, -41]);
        expect(plan.valid).toBe(false);
    });

    it("rejects an empty part even when the totals agree", () => {
        const plan = splitPlan(100, [100, 0]);
        expect(plan.remainder).toBe(0);
        expect(plan.valid).toBe(false);
    });
});

describe("split divider editing", () => {
    it("maps uneven amounts to cumulative stops", () => {
        const initial = allocation([1, 49, 51]);
        expect(initial.stops).toEqual([1, 50, 101]);
        expect(initial.delta).toBe(0);
    });

    it("moves only the two neighbors of the first divider", () => {
        const moved = allocation([20, 30, 50], { boundary: [0, 32] });
        expect(moved.parts).toEqual([32, 18, 50]);
        expect(moved.stops).toEqual([32, 50, 100]);
    });

    it("leaves a cent in the last part when dragging beyond the total", () => {
        const moved = allocation([20, 30, 50], { boundary: [1, 200] });
        expect(moved.parts).toEqual([20, 79, 1]);
        expect(moved.stops).toEqual([20, 99, 100]);
    });

    it("clamps a negative shift without changing interior amounts", () => {
        const moved = allocation([20, 30, 50], { shift: -100 });
        expect(moved.parts).toEqual([1, 30, 69]);
        expect(moved.delta).toBe(-19);
    });

    it("round trips edited stops through the expense sign conversion", () => {
        const moved = allocation([20, 30, 50], { shift: 5 });
        const plan = splitPlan(-100, moved.parts);
        expect(plan.signed).toEqual([-25, -30, -45]);
        expect(plan.valid).toBe(true);
    });
});
