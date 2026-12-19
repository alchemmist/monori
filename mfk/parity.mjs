import { deepStrictEqual } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import init, { calculate } from "../target/mfk-web/mfk_wasm.js";

await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const catalog = JSON.parse(readFileSync("mfk/scenarios/refunds.json", "utf8"));
deepStrictEqual(new Set(catalog.map(({ id }) => id)).size, catalog.length, "duplicate scenario ID");
for (const { id, facts, expected } of catalog) {
    const input = JSON.stringify(facts);
    const cli = execFileSync("target/release/mfk-cli", ["calculate"], { input });
    deepStrictEqual(JSON.parse(cli.toString()), expected, `${id}: CLI`);
    if (facts.refunds.length > 1) {
        deepStrictEqual(
            JSON.parse(
                calculate(JSON.stringify({ ...facts, refunds: [...facts.refunds].reverse() })),
            ),
            expected,
            `${id}: reversed refunds`,
        );
    }
    const python = execFileSync(
        "target/mfk-env/bin/python",
        ["-c", "import sys, monori_mfk; print(monori_mfk.calculate(sys.stdin.read()))"],
        { input },
    );
    deepStrictEqual(JSON.parse(python.toString()), expected, `${id}: Python`);
    deepStrictEqual(JSON.parse(calculate(input)), expected, `${id}: WASM`);
    console.log(`${id}: CLI, Python and WASM passed`);
}
