import { expect, it, vi } from "vitest";
import { Ledger, Session } from "../../mfk/mfk_wasm.js";
import { buildSnapshot } from "../test/render.js";
import { dashboard, economicReport } from "./kernel.js";
import { nativeSnapshot, scopedReport } from "./ledger.js";

const size = Number(import.meta.env["VITE_MFK_ROWS"] ?? 12);
const now = new Date(2026, 2, 15);
const seed = buildSnapshot({ accounts: [{ id: 1 }, { id: 2 }] });
function history(amount: number) {
    const [row] = buildSnapshot({ transactions: [{ id: 1, categoryId: 2, amount }] }).transactions;
    return new Ledger(
        Array.from({ length: size }, (_, i) => ({
            ...row!,
            hidden: false,
            refundIds: [],
            refundAmounts: {},
            splits: [],
            id: i + 1,
            accountId: (i % 2) + 1,
            amount: amount - (i % 2),
            date: i >= size / 2 ? "2026-03-01" : "2026-02-01",
        })),
    );
}

it("shares one native report session across scopes, not ledger replacements", () => {
    const ledger = history(-100);
    const open = vi.spyOn(Ledger.prototype, "session");
    const execute = vi.spyOn(Session.prototype, "execute");
    function release() {
        for (const result of open.mock.results) if (result.type === "return") result.value.free();
        open.mockClear();
        execute.mockClear();
    }
    function run(reuse: boolean) {
        const source = nativeSnapshot(seed, ledger, size);
        const snapshot = () => (reuse ? source : nativeSnapshot(seed, ledger, size));
        const account = (reportAccount: number) => scopedReport(snapshot(), { reportAccount });
        const home = () => dashboard(snapshot(), now, [], []);
        const steps = [
            () => economicReport(snapshot()),
            () => economicReport(account(1)),
            () => economicReport(account(2)),
            () => economicReport(scopedReport(account(1), { reportAsOf: "2026-02-28" })),
            () => economicReport(account(1)),
            home,
            () => economicReport(snapshot()),
            home,
        ];
        let sessions = 0,
            calls = 0,
            bytes = 0;
        const times: number[] = [];
        const values = steps.map((step) => {
            const start = performance.now();
            const value = step();
            times.push(performance.now() - start);
            if (!reuse) {
                collect();
            }
            return value;
        });
        function collect() {
            sessions += open.mock.calls.length;
            calls += execute.mock.calls.length;
            for (const [input] of [...open.mock.calls, ...execute.mock.calls])
                bytes += new TextEncoder().encode(input).length;
            release();
        }
        if (reuse) collect();
        expect(sessions).toBe(reuse ? 1 : 8);
        expect(calls).toBe(reuse ? 5 : 8);
        return { values, times, sessions, calls, bytes };
    }
    try {
        const samples = Number(import.meta.env["VITE_MFK_SAMPLES"] ?? 0);
        expect(Number.isSafeInteger(samples) && samples >= 0).toBe(true);
        for (let i = 0; i <= samples; i++) {
            const first = run(i % 2 === 0),
                second = run(i % 2 !== 0);
            const [shared, fresh] =
                i % 2 === 0 ? ([first, second] as const) : ([second, first] as const);
            expect(shared.bytes).toBeLessThan(fresh.bytes);
            expect(shared.values).toEqual(fresh.values);
            expect(shared.values[1]).not.toEqual(shared.values[3]);
            expect(shared.values[1]).not.toEqual(shared.values[2]);
            if (i > 0)
                for (const [mode, { times, sessions, calls, bytes }] of Object.entries({
                    shared,
                    fresh,
                }))
                    console.log(JSON.stringify({ size, mode, times, sessions, calls, bytes }));
        }
        const original = nativeSnapshot(seed, ledger, size);
        const before = economicReport(original);
        const replacement = history(-200);
        try {
            const updated = nativeSnapshot(seed, replacement, size);
            const after = economicReport(updated);
            expect(economicReport(updated)).toBe(after);
            expect(after).not.toEqual(before);
            expect(economicReport(original)).toBe(before);
            expect(open).toHaveBeenCalledTimes(2);
        } finally {
            replacement.free();
        }
    } finally {
        release();
        open.mockRestore();
        execute.mockRestore();
        ledger.free();
    }
}, 300000);
