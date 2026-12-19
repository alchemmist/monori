import { deepStrictEqual } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import init, { calculate } from "../target/mfk-web/mfk_wasm.js";

await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const catalog = JSON.parse(readFileSync("mfk/scenarios/refunds.json", "utf8"));
deepStrictEqual(new Set(catalog.map(({ id }) => id)).size, catalog.length, "duplicate scenario ID");
const failures = [];
const runtimes = {
    CLI: (input) => execFileSync("target/release/mfk-cli", ["calculate"], { input }).toString(),
    Python: (input) =>
        execFileSync(
            "target/mfk-env/bin/python",
            ["-c", "import sys, monori_mfk; print(monori_mfk.calculate(sys.stdin.read()))"],
            { input },
        ).toString(),
    WASM: calculate,
};
for (const { id, facts, expected } of catalog) {
    const variants = new Map([["original", facts]]);
    if (facts.refunds.length > 1)
        variants.set("reversed", { ...facts, refunds: [...facts.refunds].reverse() });
    for (const [order, variant] of variants) {
        const input = JSON.stringify(variant);
        for (const [runtime, run] of Object.entries(runtimes)) {
            const label = `${id} (${order}): ${runtime}`;
            try {
                deepStrictEqual(JSON.parse(run(input)), expected);
                console.log(`${label} passed`);
            } catch (cause) {
                failures.push(new Error(label, { cause }));
            }
        }
    }
}
if (failures.length) throw new AggregateError(failures, "MFK parity failures");
