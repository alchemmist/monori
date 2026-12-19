import { deepStrictEqual } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import init, { calculate } from "../target/mfk-web/mfk_wasm.js";

await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const catalog = JSON.parse(readFileSync("mfk/scenarios/refunds.json", "utf8"));
for (const { id, facts, expected } of catalog) {
    const input = JSON.stringify(facts);
    const python = execFileSync(
        "target/mfk-env/bin/python",
        ["-c", "import sys, monori_mfk; print(monori_mfk.calculate(sys.stdin.read()))"],
        { input },
    );
    deepStrictEqual(JSON.parse(python.toString()), expected, `${id}: Python`);
    deepStrictEqual(JSON.parse(calculate(input)), expected, `${id}: WASM`);
    console.log(`${id}: Python and WASM passed`);
}
