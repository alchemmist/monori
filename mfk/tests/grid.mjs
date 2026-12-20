import { deepStrictEqual, strictEqual } from "node:assert";
import { readFileSync } from "node:fs";
import { exportBasis } from "./basis.mjs";
import { gzipSync } from "node:zlib";
import init, { BudgetBasis, Session } from "../../target/mfk-web/mfk_wasm.js";

const wasm = await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
const context = {
    from: "2020-01",
    through: "2027-12",
    as_of: "2027-12-31",
    known_at: "2027-12-31",
};
function timed(f) {
    const start = performance.now();
    const value = f();
    return [value, performance.now() - start];
}
function verify(table, months) {
    const [version, n, g] = table;
    strictEqual(version, 1n);
    const ids = table.slice(3, 3 + Number(n));
    const groups = table.slice(3 + Number(n), 3 + Number(n + g));
    const expected = [1n, n, g, ...ids, ...groups];
    for (const month of Object.values(months)) {
        strictEqual(Object.keys(month.categories).length, ids.length);
        strictEqual(Object.keys(month.groups).length, groups.length);
        for (const id of ids) {
            const c = month.categories[id];
            expected.push(...[c.assigned, c.outflow, c.balance, c.spent].map(BigInt));
        }
        for (const id of groups) {
            const c = month.groups[id];
            expected.push(...[c.assigned, c.outflow, c.positive].map(BigInt));
        }
        expected.push(
            ...[
                month.inflow,
                month.refunds,
                month.available,
                month.assigned,
                month.cash_deficit,
                month.overspent,
            ].map(BigInt),
        );
    }
    deepStrictEqual(table, BigInt64Array.from(expected));
}
function benchmark(n) {
    const snapshot = {
        accounts: [{ id: 1, currency: "RUB" }],
        groups: [
            { id: 1, kind: "expense" },
            { id: 2, kind: "goal" },
        ],
        categories: Array.from({ length: 25 }, (_, i) => ({
            id: i + 1,
            groupId: i === 24 ? 2 : 1,
        })),
        transactions: Array.from({ length: n }, (_, i) => ({
            id: i + 1,
            date: `2026-${String(1 + (i % 12)).padStart(2, "0")}-12`,
            accountId: 1,
            categoryId: 1 + (i % 24),
            amount: -100,
        })),
        transfers: [],
    };
    if (process.argv.includes("--basis")) {
        let seed = 42;
        const sample = (n) => {
            seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
            return Math.floor((seed / 4294967296) * n);
        };
        for (const row of snapshot.transactions) {
            row.date = `${2020 + sample(8)}-${String(sample(12) + 1).padStart(2, "0")}-${String(sample(28) + 1).padStart(2, "0")}`;
            row.amount = -1 - sample(500000);
            row.categoryId = 1 + sample(24);
        }
    }
    const [input, encode] = timed(() => JSON.stringify({ snapshot, floor: context.from }));
    const packet = process.argv.includes("--basis")
        ? exportBasis(snapshot, context.from, true)
        : null;
    let binaryResult;
    if (packet) {
        const [basis, decode] = timed(() => new BudgetBasis(packet));
        const [result, render] = timed(() => basis.table(context.through, [1n, 2026n, 1n, 1000n]));
        binaryResult = result;
        basis.free();
        console.log({
            n,
            packet: packet.length,
            compressed: gzipSync(packet).length,
            jsonCompressed: gzipSync(input).length,
            decode,
            render,
        });
    }
    const [session, load] = timed(() => new Session(input));
    try {
        const action = (amount) =>
            JSON.stringify({
                budget_grid: {
                    context,
                    budgets: [{ year: 2026, month: 1, categoryId: 1, amount }],
                },
            });
        const [table, first] = timed(() => session.budget_table(action(1000)));
        if (binaryResult) deepStrictEqual(binaryResult, table);
        const json = session.execute(action(1000));
        verify(table, JSON.parse(json).budget.months);
        const median = (run) =>
            Array.from({ length: 31 }, (_, i) => timed(() => run(action(1001 + i)))[1]).sort(
                (a, b) => a - b,
            )[15];
        const packed = median((input) => session.budget_table(input));
        const decodedJSON = median((input) => JSON.parse(session.execute(input)));
        console.log({
            n,
            encode,
            load,
            first,
            packed,
            decodedJSON,
            tableBytes: table.byteLength,
            jsonBytes: Buffer.byteLength(json),
            wasmMiB: wasm.memory.buffer.byteLength / 1048576,
        });
    } finally {
        session.free();
    }
}
for (const n of [1000, 10000, 100000]) benchmark(n);
if (process.argv.includes("--million")) benchmark(1000000);
