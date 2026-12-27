import { deepStrictEqual, throws } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import init, {
    apply_ledger_delta,
    calculate,
    convert_minor,
    LedgerPage,
    Session,
} from "../../target/mfk-web/mfk_wasm.js";

await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const max = "9223372036854775807";
const min = "-9223372036854775808";
const conversions = [
    [["0", "1", "1", "1", "1"], "0"],
    [["-5", "1", "3", "2", "3"], "-2"],
    [["3", "1", "3", "2", "3"], "2"],
    [["1", "2", "5", "1", "3"], "1"],
    [["-1", "4", "5", "3", "10"], "-3"],
    [[min, max, max, max, max], min],
    [[max, max, max, max, max], max],
    [[max, "2", "1", "1", "1"], "Overflow"],
    [["0", "0", "1", "1", "1"], "InvalidRate"],
    [["0", "1", "1", "1", "-1"], "InvalidRate"],
];
const native = execFileSync(
    "target/mfk-env/bin/python",
    [
        "-c",
        `import json, sys, monori_mfk
from fractions import Fraction
for args, _ in json.load(sys.stdin):
    amount, sn, sd, dn, dd = map(int, args)
    try:
        result = monori_mfk.convert_minor(amount, sn, sd, dn, dd)
        assert result == round(Fraction(amount * sn * dd, sd * dn))
        print(result)
    except OverflowError:
        print("Overflow")
    except ValueError:
        print("InvalidRate")`,
    ],
    { input: JSON.stringify(conversions), encoding: "utf8" },
);
deepStrictEqual(
    native.trim().split("\n"),
    conversions.map(([, expected]) => expected),
);
for (const [args, expected] of conversions) {
    if (["Overflow", "InvalidRate"].includes(expected)) {
        throws(
            () => convert_minor(...args),
            (error) => error === expected,
        );
    } else {
        deepStrictEqual(convert_minor(...args), expected);
    }
}
for (const malformed of ["01", "-0", "1.5", "9223372036854775808"]) {
    throws(() => convert_minor(malformed, "1", "1", "1", "1"), /invalid integer/);
}

const catalog = ["refunds", "snapshots"].flatMap((name) =>
    JSON.parse(readFileSync(`mfk/tests/scenarios/${name}.json`, "utf8")),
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
    const anchor = checks === undefined ? expected : checks;
    if (
        !anchor ||
        typeof anchor !== "object" ||
        Array.isArray(anchor) ||
        !Object.keys(anchor).length
    )
        throw new Error(`${id}: empty or invalid anchor`);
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
    let reference = expected;
    for (const [order, variant] of variants) {
        const input = JSON.stringify(variant);
        for (const [runtime, run] of Object.entries(runtimes)) {
            const label = `${id} (${order}): ${runtime}`;
            try {
                const output = JSON.parse(run(input));
                if (checks) {
                    for (const [path, value] of Object.entries(checks)) {
                        let actual = output;
                        for (const token of path.slice(1).split("/")) {
                            const key = token.replaceAll("~1", "/").replaceAll("~0", "~");
                            deepStrictEqual(
                                Object.hasOwn(actual, key),
                                true,
                                `${id}: missing ${path}`,
                            );
                            actual = actual[key];
                        }
                        deepStrictEqual(actual, value, `${id}: ${path}`);
                    }
                }
                reference ??= output;
                deepStrictEqual(output, reference);
                console.log(`${label} passed`);
            } catch (cause) {
                failures.push(new Error(label, { cause }));
            }
        }
    }
    if (checks && reference?.effects) {
        try {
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
        } catch (cause) {
            failures.push(new Error(`${id}: session`, { cause }));
        }
    }
}
if (failures.length) throw new AggregateError(failures, "MFK parity failures");

const ledger = new LedgerPage(
    execFileSync("target/mfk-env/bin/python", [
        "-c",
        `import monori_mfk, sys
from types import SimpleNamespace as Record
part = Record(id=3, uid="split-a", category_id=5, amount=-123, comment="")
row = Record(id=1, date="2026-02-01", amount=-123, description="Чай", mcc="", comment="",
    source="manual", hidden=False, bank_category="", category_id=None, account_id=1,
    transfer_id=None, refund_of_id=None, refund_part_id=None, refund_ids=[2], currency="RUB",
    card="", bank_url=None, splits=[part], refund_amounts={2:50})
sys.stdout.buffer.write(monori_mfk.ledger_page(100, [row]))`,
    ]),
);
deepStrictEqual(ledger.total(), 100);
deepStrictEqual(ledger.count(), 1);
const [entry] = ledger.window(0, 1, 5n);
deepStrictEqual(entry.description, "Чай");
deepStrictEqual(entry.amount, -123);
deepStrictEqual(entry.refundAmounts, { 2: 50 });
deepStrictEqual(entry.splits[0].uid, "split-a");
deepStrictEqual(ledger.window(0, 1, 6n), []);
ledger.free();

const [base, delta, target] = execFileSync("target/mfk-env/bin/python", [
    "-c",
    `import monori_mfk as m, base64
from types import SimpleNamespace as Record
def row(i, text):
    return Record(id=i, date="2026-02-01", amount=-100, description=text, mcc="", comment="",
        source="manual", hidden=False, bank_category="", category_id=None, account_id=1,
        transfer_id=None, refund_of_id=None, refund_part_id=None, refund_ids=[], currency="RUB",
        card="", bank_url=None, splits=[], refund_amounts={})
a = m.ledger_page(3, [row(3, "keep"), row(2, "edit"), row(1, "delete")])
b = m.ledger_page(3, [row(4, "insert"), row(3, "keep"), row(2, "edited")])
for packet in (a, m.ledger_delta(a, b), b): print(base64.b64encode(packet).decode())`,
])
    .toString()
    .trim()
    .split("\n")
    .map((line) => Buffer.from(line, "base64"));
deepStrictEqual(Buffer.from(apply_ledger_delta(base, delta)), target);
throws(() => apply_ledger_delta(base, delta.subarray(0, -1)));
