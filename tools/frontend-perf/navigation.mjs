import fs from "node:fs/promises";
import { waitForNavigationTarget } from "./navigation-ready.mjs";
import { chromium } from "@playwright/test";
import config from "./config.json" with { type: "json" };

const [tokenFile, outputFile, single] = process.argv.slice(2);
const baseURL = process.env.PERF_BASE_URL;

if (!tokenFile || !outputFile) {
    throw new Error("usage: node navigation.mjs TOKEN_FILE OUTPUT_FILE");
}
if (!baseURL) throw new Error("PERF_BASE_URL is required");

const { token } = JSON.parse(await fs.readFile(tokenFile, "utf8"));
if (typeof token !== "string" || token === "") throw new Error("perf token is missing");

const browser = await chromium.launch();
const results = [];

try {
    for (const scenario of config.navigationScenarios) {
        if (single && single !== scenario.id) continue;
        const valuesMs = [];
        for (let run = 0; run < (single ? 1 : config.runs); run += 1) {
            const context = await browser.newContext({ viewport: { width: 1600, height: 900 } });
            const page = await context.newPage();
            let pageError = false;
            if (single) {
                page.on("pageerror", () => {
                    pageError = true;
                });
            }
            await page.addInitScript((accessToken) => {
                localStorage.setItem("monori_token", accessToken);
            }, token);
            await page.goto(new URL(scenario.startPath, baseURL).toString());
            await page.locator(".year-grid").waitFor({ timeout: 90000 });
            // BudgetBootstrap paints a read-only grid before the real toolbar and
            // the loader can still intercept input. Measure SPA navigation, not boot.
            await page.getByText("Month", { exact: true }).last().waitFor({ timeout: 90000 });
            await page.locator(".loader-overlay").waitFor({ state: "hidden", timeout: 90000 });

            await page.evaluate(() => performance.mark("monori-perf-navigation-start"));
            if (scenario.action === "month") {
                await page.getByText("Month", { exact: true }).last().click();
            } else {
                await page.locator(".sidebar__item", { hasText: scenario.action }).first().click();
            }
            await waitForNavigationTarget(page, scenario.readySelector);
            await page.evaluate(
                () =>
                    new Promise((resolve) => {
                        requestAnimationFrame(() => requestAnimationFrame(resolve));
                    }),
            );
            const duration = await page.evaluate(() => {
                performance.mark("monori-perf-navigation-end");
                return performance.measure(
                    "monori-perf-navigation",
                    "monori-perf-navigation-start",
                    "monori-perf-navigation-end",
                ).duration;
            });
            if (pageError) throw new Error(`Page error in ${scenario.id}`);
            valuesMs.push(duration);
            await context.close();
        }
        results.push({ id: scenario.id, label: scenario.label, valuesMs });
    }
} finally {
    await browser.close();
}

await fs.writeFile(outputFile, JSON.stringify({ scenarios: results }, null, 2) + "\n");
