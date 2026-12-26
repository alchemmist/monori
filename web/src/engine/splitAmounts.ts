import { z } from "zod";
import { utility, number } from "./kernel.js";
export function splitPlan(total: number, parts: number[]) {
    const schema = z.object({
        signed: z.array(z.string()),
        valid: z.boolean(),
        remainder: z.string(),
    });
    const plan = utility(schema, { split: { total, parts, magnitudes: true } });
    const signed = plan.signed.map(number);
    const remainder = number(plan.remainder);
    return { signed, remainder, valid: plan.valid };
}
export const signedSplitAmount = (magnitude: number, transactionAmount: number) =>
    splitPlan(transactionAmount, [magnitude]).signed[0]!;
export const evenAmounts = (total: number, count: number) =>
    utility(z.array(z.string()), { even: { total, count } }).map(number);
export const reshape = (source: number, recipient: number, next: number) =>
    number(utility(z.string(), { reshape: { source, recipient, next } }));

const allocationSchema = z.object({
    parts: z.array(z.string()),
    stops: z.array(z.string()),
    delta: z.string(),
});
export function allocation(
    parts: number[],
    edit?: { boundary: [number, number] } | { shift: number },
) {
    const result = utility(allocationSchema, { allocation: { parts, ...edit } });
    return {
        parts: result.parts.map(number),
        stops: result.stops.map(number),
        delta: number(result.delta),
    };
}
