import { deepStrictEqual } from "node:assert";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";

import { exportBasis } from "./basis.mjs";

const { chromium } = createRequire(new URL("../../web/package.json", import.meta.url))(
    "playwright",
);
const cases = ["refunds", "snapshots"].flatMap((name) =>
    JSON.parse(readFileSync(`mfk/tests/scenarios/${name}.json`, "utf8")),
);
const browser = await chromium.launch();
try {
    const page = await browser.newPage();
    const snapshot = {
        accounts: [{ id: 1, currency: "RUB", openingBalance: 8000 }],
        groups: [{ id: 1, kind: "expense" }],
        categories: [{ id: 2, groupId: 1 }],
        transactions: [
            { id: 1, date: "2026-01-03", accountId: 1, categoryId: 2, amount: -1000 },
            { id: 2, date: "2026-02-01", accountId: 1, categoryId: 2, amount: 500, refundOfId: 1 },
        ],
        budgets: [{ year: 2026, month: 1, categoryId: 2, amount: 500 }],
    };
    const floor = "2026-01";
    const assets = new Map([
        [
            "/api/budgets/basis",
            { body: exportBasis(snapshot, floor), contentType: "application/vnd.monori.mfk" },
        ],
        ["/", { body: "<!doctype html>", contentType: "text/html" }],
        ["/mfk_wasm.js", { path: "target/mfk-web/mfk_wasm.js", contentType: "text/javascript" }],
        [
            "/mfk_wasm_bg.wasm",
            { path: "target/mfk-web/mfk_wasm_bg.wasm", contentType: "application/wasm" },
        ],
    ]);
    await page.route("**/*", (route) => {
        const asset = assets.get(new URL(route.request().url()).pathname);
        return asset ? route.fulfill(asset) : route.abort();
    });
    await page.goto("https://mfk.invalid/");
    const tables = await page.evaluate(
        async ({ snapshot, floor }) => {
            const kernel = await import("/mfk_wasm.js");
            await kernel.default();
            const response = await fetch(`/api/budgets/basis?floor=${floor}`);
            const basis = new kernel.BudgetBasis(new Uint8Array(await response.arrayBuffer()));
            const session = new kernel.Session(JSON.stringify({ snapshot, floor }));
            const context = {
                from: floor,
                through: "2026-12",
                known_at: "9999-12-31",
                as_of: "9999-12-31",
            };
            const results = [500, 0, 5000, 500].map((amount) => {
                const edits = amount === 500 ? [] : [2n, 2026n, 1n, BigInt(amount)];
                const budgets = [{ ...snapshot.budgets[0], amount }];
                return [
                    Array.from(basis.table(context.through, edits), String),
                    Array.from(
                        session.budget_table(JSON.stringify({ budget_grid: { context, budgets } })),
                        String,
                    ),
                ];
            });
            basis.free();
            session.free();
            return results;
        },
        { snapshot, floor },
    );
    for (const [actual, expected] of tables) deepStrictEqual(actual, expected);
    const results = await page.evaluate(
        async (inputs) => {
            const kernel = await import("/mfk_wasm.js");
            await kernel.default();
            if (typeof kernel.calculate !== "function")
                throw new Error("Missing WASM calculate export");
            return inputs.map((input) => JSON.parse(kernel.calculate(JSON.stringify(input))));
        },
        cases.map((c) => c.facts),
    );
    for (const [index, { facts, id }] of cases.entries())
        deepStrictEqual(
            results[index],
            JSON.parse(
                execFileSync("target/release/mfk-cli", ["calculate"], {
                    input: JSON.stringify(facts),
                }),
            ),
            id,
        );
    console.log(
        `${cases.length} scenarios matched the release CLI in Chromium ${browser.version()}`,
    );
} finally {
    await browser.close();
}
