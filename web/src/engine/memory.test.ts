import { it, expect } from "vitest";
import init from "../../mfk/mfk_wasm.js";
import { buildSnapshot } from "../test/render.js";
import { economicReport, project } from "./kernel.js";
import { scopedReport } from "./ledger.js";

it("profiles report retention through scopes, floor switches and replacements", async () => {
    const profile = typeof globalThis.gc === "function";
    const { memory } = await init();
    function generation(amount: number) {
        return buildSnapshot({
            transactions: Array.from({ length: profile ? 500 : 5 }, (_, i) => ({
                id: i + 1,
                amount,
                date: "2025-01-01",
                categoryId: 2,
            })),
        });
    }
    let source = generation(-10);
    async function sample(phase: string) {
        if (!profile) return;
        for (let i = 0; i < 3; i++) {
            globalThis.gc?.();
            await new Promise((resolve) => setTimeout(resolve, 0));
        }
        console.log(
            JSON.stringify({
                phase,
                heap: process.memoryUsage().heapUsed,
                wasm: memory.buffer.byteLength,
            }),
        );
    }
    const query = (i: number) => {
        const reportAsOf = new Date(Date.UTC(2025, 0, i + 1)).toISOString().slice(0, 10);
        const scope = scopedReport(source, { reportAsOf });
        expect(economicReport(scope)).toEqual(project(scope).analytics);
    };
    query(0);
    await sample("initial");
    for (let i = 1; i <= (profile ? 512 : 65); i++) query(i);
    await sample("scopes");
    for (let i = 0; i < 32; i++) project(source, { floor: i % 2 ? "2024-12" : "2025-01" });
    await sample("floors");
    for (let i = 1; i <= 32; i++) {
        source = generation(-i);
        query(0);
    }
    await sample("replacements");
    expect(project(source).analytics.totals.expense).toBe(profile ? "16000" : "160");
}, 60000);
