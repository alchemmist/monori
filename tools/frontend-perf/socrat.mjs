import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";
import lighthouse from "lighthouse";
import puppeteer from "puppeteer-core";
import config from "./config.json" with { type: "json" };
import auth from "./lhci-auth.cjs";
import { evaluate, measureRoute, validateProfile, outcome, nativeReport } from "./absolute.mjs";

const base = new URL(process.env.PERF_BASE_URL ?? "http://127.0.0.1:8000");
if (base.protocol !== "http:" || base.hostname !== "127.0.0.1" || base.username || base.password)
    throw new Error("Loopback only");
const budgets = JSON.parse(await readFile(process.argv[2], "utf8"));
const metrics = validateProfile(config, budgets, process.env.COMPUTE_PROFILE);
const chrome =
    budgets.profile === "hosted-shadow" && process.env.RUNNER_ENVIRONMENT === "github-hosted"
        ? "/opt/google/chrome/chrome"
        : chromium.executablePath();
const environment = {
    profile: budgets.profile,
    revision: process.env.SOURCE_SHA,
    machine: process.env.COMPUTE_MACHINE,
    node: process.version,
    platform: process.platform,
    arch: process.arch,
    chrome: execFileSync(chrome, ["--version"], { encoding: "utf8" }).trim(),
    lighthouse: createRequire(import.meta.url)("lighthouse/package.json").version,
};
if (
    config.navigationScenarios.some(
        (scenario) => new URL(scenario.startPath, base).origin !== base.origin,
    )
)
    throw new Error("Unsafe navigation origin");
if (process.argv[3] && (!environment.machine || !/^[0-9a-f]{40}$/.test(environment.revision)))
    throw new Error("Expected COMPUTE_MACHINE and SOURCE_SHA for recording");
const dir = await mkdtemp(join(tmpdir(), "monori-perf-"));
const token = join(dir, "token.json");
Object.assign(process.env, {
    PERF_TOKEN_FILE: token,
    PERF_CHROME_PATH: chrome,
    PERF_BASE_URL: base.origin,
});
const settings = createRequire(import.meta.url)("./lighthouserc.cjs").ci.collect.settings;
function child(script, ...args) {
    const path = fileURLToPath(new URL(script, import.meta.url));
    try {
        execFileSync(process.execPath, [path, token, ...args], {
            stdio: "ignore",
            timeout: 300000,
        });
    } catch {
        throw new Error(`${script} failed`);
    }
}
const rows = [];
try {
    child("prepare.mjs");
    for (const route of config.lighthouseRoutes) {
        const url = new URL(route.path, base).href;
        if (new URL(url).origin !== base.origin) throw new Error("Unsafe route origin");
        const limits = budgets.routes[route.id];
        const result = await evaluate(route.id, limits, budgets.margin, async () => {
            const browser = await puppeteer.launch({
                executablePath: chrome,
                headless: true,
                args: ["--disable-dev-shm-usage", "--disable-background-networking"],
            });
            try {
                await auth(browser, { url });
                const port = Number(new URL(browser.wsEndpoint()).port);
                const { lhr } = await lighthouse(url, { ...settings, port, logLevel: "error" });
                return measureRoute(lhr, url, metrics);
            } finally {
                await browser.close();
            }
        });
        rows.push(result);
        console.log(JSON.stringify(result));
    }
    const file = join(dir, "navigation.json");
    for (const expected of config.navigationScenarios) {
        const result = await evaluate(
            expected.id,
            { navigation: budgets.navigation[expected.id] },
            budgets.margin,
            async () => {
                await rm(file, { force: true });
                child("navigation.mjs", file, expected.id);
                const { scenarios } = JSON.parse(await readFile(file, "utf8"));
                if (
                    scenarios.length !== 1 ||
                    scenarios[0].id !== expected.id ||
                    scenarios[0].valuesMs.length !== 1
                )
                    throw new Error("Incomplete navigation");
                return { navigation: scenarios[0].valuesMs[0] };
            },
        );
        rows.push(result);
        console.log(JSON.stringify(result));
    }
} finally {
    await rm(dir, { recursive: true, force: true });
}
if (process.argv[3])
    await writeFile(
        process.argv[3],
        JSON.stringify({ id: randomUUID(), environment, rows }) + "\n",
        { flag: "wx", mode: 0o600 },
    );
const result = outcome(budgets.profile, rows);
if (process.argv[4]) {
    await writeFile(process.argv[4], JSON.stringify(nativeReport(result)) + "\n", {
        flag: "wx",
        mode: 0o600,
    });
}
console.log("SOCRAT_RESULT " + JSON.stringify(result));
