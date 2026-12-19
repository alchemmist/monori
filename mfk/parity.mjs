import { deepStrictEqual } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import init, { calculate, Session } from "../target/mfk-web/mfk_wasm.js";

await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const catalog = ["refunds", "snapshots"].flatMap((name) =>
    JSON.parse(readFileSync(`mfk/scenarios/${name}.json`, "utf8")),
);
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
for (const { id, facts, expected, checks } of catalog) {
    deepStrictEqual(typeof id === "string" && id.length > 0, true, "missing case id");
    deepStrictEqual(
        Number(expected !== undefined) + Number(checks !== undefined),
        1,
        `${id}: supply exactly one of expected or checks`,
    );
    const variants = new Map([["original", facts]]);
    if (facts.refunds?.length > 1)
        variants.set("reversed-refunds", { ...facts, refunds: [...facts.refunds].reverse() });
    if (facts.state?.facts.length > 1)
        variants.set("reversed-facts", {
            ...facts,
            state: { ...facts.state, facts: [...facts.state.facts].reverse() },
        });
    if (facts.action?.preview)
        variants.set("apply", { ...facts, action: { apply: facts.action.preview } });
    const reference = checks ? JSON.parse(runtimes.CLI(JSON.stringify(facts))) : expected;
    if (checks) {
        deepStrictEqual(Object.keys(checks).length > 0, true, `${id}: empty checks`);
        for (const [path, value] of Object.entries(checks)) {
            let actual = reference;
            for (const token of path.slice(1).split("/")) {
                const key = token.replaceAll("~1", "/").replaceAll("~0", "~");
                deepStrictEqual(Object.hasOwn(actual, key), true, `${id}: missing ${path}`);
                actual = actual[key];
            }
            deepStrictEqual(actual, value, `${id}: ${path}`);
        }
        if (reference.effects) {
            const native = execFileSync(
                "target/mfk-env/bin/python",
                [
                    "-c",
                    [
                        "import json, sys, monori_mfk",
                        "r=json.load(sys.stdin)",
                        "session=monori_mfk.Session(json.dumps(r['state']))",
                        "print(session.execute(json.dumps(r['action'])))",
                    ].join("\n"),
                ],
                { input: JSON.stringify(facts) },
            );
            deepStrictEqual(JSON.parse(native), reference, `${id}: Python session`);
            const session = new Session(JSON.stringify(facts.state));
            try {
                deepStrictEqual(
                    JSON.parse(session.execute(JSON.stringify(facts.action))),
                    reference,
                );
            } finally {
                session.free();
            }
        }
    }
    for (const [order, variant] of variants) {
        const input = JSON.stringify(variant);
        for (const [runtime, run] of Object.entries(runtimes)) {
            const label = `${id} (${order}): ${runtime}`;
            try {
                deepStrictEqual(JSON.parse(run(input)), reference);
                console.log(`${label} passed`);
            } catch (cause) {
                failures.push(new Error(label, { cause }));
            }
        }
    }
}
if (failures.length) throw new AggregateError(failures, "MFK parity failures");
