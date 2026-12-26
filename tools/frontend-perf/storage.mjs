import { ok } from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

if (!process.argv[2] || !process.env.PERF_BASE_URL)
    throw new Error("usage: PERF_BASE_URL=... node storage.mjs TOKEN_FILE DISPLAYED_COUNT");
const { token } = JSON.parse(await readFile(process.argv[2], "utf8"));
ok(typeof token === "string" && token.length > 0);
const url = new URL("/transactions", process.env.PERF_BASE_URL);
const count = Number(process.argv[3]);
ok(
    Number.isSafeInteger(count) && count > 100,
    "Pass the final unfiltered counter for a paginated demo ledger",
);
const browser = await chromium.launch();
try {
    for (let pair = 1; pair <= 3; pair++) {
        for (const sqlite of pair % 2 ? [false, true] : [true, false]) {
            const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
            await page.addInitScript(
                ({ token, sqlite }) => {
                    localStorage.setItem("monori_token", token);
                    if (sqlite) localStorage.setItem("monori_ledger_storage", "sqlite");
                },
                { token, sqlite },
            );
            const statuses = [];
            page.on("response", (response) => {
                if (new URL(response.url()).pathname === "/api/transactions")
                    statuses.push(response.status());
            });
            for (const warm of [false, true]) {
                statuses.length = 0;
                if (warm) await page.reload();
                else await page.goto(url.href);
                await page
                    .locator(".tx-count")
                    .getByText(`${count} transactions`, { exact: true })
                    .waitFor();
                const counterMs = await page.evaluate(() => Math.round(performance.now()));
                if (sqlite)
                    await page.evaluate(() =>
                        navigator.locks.request("monori-encrypted-ledger-v1", () => undefined),
                    );
                console.log(JSON.stringify({ pair, sqlite, warm, counterMs, statuses }));
            }
            await page.close();
        }
    }
} finally {
    await browser.close();
}
