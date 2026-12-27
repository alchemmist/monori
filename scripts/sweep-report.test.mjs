import assert from "node:assert/strict";
import test from "node:test";
import { frontend, backend } from "./sweep-report.mjs";

test("export locations without source, patches or diagnostics", () => {
    const report = frontend({
        "src/x.ts": {
            source: "PRIVATE",
            mutants: [
                { status: "Timeout" },
                { status: "Killed" },
                ...["Survived", "NoCoverage"].map((status) => ({
                    id: status,
                    status,
                    location: { start: { line: 2, column: 3 } },
                    replacement: "PRIVATE",
                })),
            ],
        },
    });
    assert.equal(report.score, 50);
    assert.equal(report.findings.length, 2);
    assert.ok(!JSON.stringify(report).includes("PRIVATE"));
});
test("match Python gate and reject truncated metadata", () => {
    const counts = { killed: 8, survived: 1, timeout: 1, suspicious: 0, no_tests: 2 };
    const result = backend(counts, [["a.py", { a: 0, b: 1, c: 5, d: 33 }]]);
    assert.equal(result.score, 80);
    assert.equal(result.findings.length, 3);
    assert.throws(() => backend(counts, []));
    assert.throws(() => backend(counts, [["a.py", { a: null }]]));
});
