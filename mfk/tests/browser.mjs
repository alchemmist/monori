import { deepStrictEqual } from "node:assert";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";

const { chromium } = createRequire(new URL("../../web/package.json", import.meta.url))(
    "playwright",
);
const cases = ["refunds", "snapshots"].flatMap((name) =>
    JSON.parse(readFileSync(`mfk/tests/scenarios/${name}.json`, "utf8")),
);
const browser = await chromium.launch();
try {
    const page = await browser.newPage();
    const assets = new Map([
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
