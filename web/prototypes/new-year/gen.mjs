/**
 * Render the real /demo dashboard with the New Year decoration overlay
 * (decoration.js/css injected, no app code touched), so variants can be
 * compared on the actual UI. Run while `npm run dev` serves the web app
 * on :5173:
 *
 *   node prototypes/new-year/gen.mjs        # all variants
 *   node prototypes/new-year/gen.mjs f      # just one (e.g. f or g)
 */
import { chromium } from "playwright";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const CSS = path.join(here, "decoration.css");
const JS = path.join(here, "decoration.js");
// optional argv filter: `node gen.mjs f` re-shoots only variant f
const VARIANTS = process.argv.slice(2).length
    ? process.argv.slice(2)
    : ["a", "b", "c", "d", "e", "f", "g"];

const browser = await chromium.launch();
const page = await browser.newPage({
    viewport: { width: 1400, height: 880 },
    deviceScaleFactor: 2,
});

await page.goto("http://localhost:5173/demo", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(2500);
await page.getByText("Dashboard", { exact: true }).first().click({ timeout: 8000 }).catch(() => {});
await page.waitForTimeout(2000);

for (const theme of ["light", "dark"]) {
    if (theme === "dark") {
        await page.evaluate(() => sessionStorage.setItem("demo-theme", "dark"));
        await page.reload({ waitUntil: "domcontentloaded" });
        await page.waitForTimeout(2500);
        await page.getByText("Dashboard", { exact: true }).first().click({ timeout: 8000 }).catch(() => {});
        await page.waitForTimeout(2000);
    }
    await page.addStyleTag({ path: CSS });
    await page.addScriptTag({ path: JS });
    for (const variant of VARIANTS) {
        await page.evaluate((v) => window.__nySet(v), variant);
        await page.waitForTimeout(900);
        const out = path.join(here, `${variant}-${theme}.png`);
        await page.screenshot({ path: out });
        console.log("shot", out);
    }
    await page.evaluate(() => window.__nyClear());
}

await browser.close();
