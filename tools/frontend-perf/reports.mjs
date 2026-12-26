import { strictEqual, ok } from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

if (!process.argv[2] || !process.env.PERF_BASE_URL)
    throw new Error("usage: PERF_BASE_URL=... node reports.mjs TOKEN_FILE");
const { token } = JSON.parse(await readFile(process.argv[2], "utf8"));
ok(typeof token === "string" && token.length > 0);
const url = new URL("/dashboard", process.env.PERF_BASE_URL).href;
const browser = await chromium.launch();
function instrument({ token, fallback }) {
    localStorage.setItem("monori_token", token);
    const stats = (window.reportStats = { opens: 0, actions: 0, localSessions: 0, longTasks: [] });
    new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) stats.longTasks.push(Math.round(entry.duration));
    }).observe({ type: "longtask", buffered: true });
    const instantiate = WebAssembly.instantiateStreaming;
    WebAssembly.instantiateStreaming = async (...args) => {
        const result = await instantiate(...args);
        if (!result.instance.exports.ledger_session) return result;
        stats.instrumented = true;
        const exports = { ...result.instance.exports };
        for (const key of ["ledger_session", "session_new"]) {
            const open = exports[key];
            if (open)
                exports[key] = (...params) => {
                    stats.localSessions++;
                    return open(...params);
                };
        }
        return { ...result, instance: { exports } };
    };
    window.Worker = class extends Worker {
        constructor(path, options) {
            const report = new URL(path, location.href).pathname.includes("report.worker");
            if (report && fallback) throw new Error("forced local report");
            super(path, options);
            if (report) {
                const start = performance.now();
                this.addEventListener("message", ({ data }) => {
                    if (data?.basis) stats.workerReadyMs = Math.round(performance.now() - start);
                });
            }
        }
        postMessage(message, options) {
            if (message?.book && message.pages) stats.opens++;
            if (message?.action && message.id) stats.actions++;
            super.postMessage(message, options);
        }
    };
}
try {
    let reference;
    for (let run = 1; run <= 3; run++)
        for (const fallback of run % 2 ? [false, true] : [true, false]) {
            const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
            await page.addInitScript(instrument, { token, fallback });
            for (const warm of [false, true]) {
                if (warm) await page.reload();
                else await page.goto(url);
                await page.locator(".dash-head").first().waitFor({ timeout: 30000 });
                await page.locator(".kpi__value").first().waitFor({ timeout: 10000 });
                const readyMs = await page.evaluate(
                    () =>
                        new Promise((resolve) =>
                            requestAnimationFrame(() =>
                                requestAnimationFrame(() => resolve(Math.round(performance.now()))),
                            ),
                        ),
                );
                const values = await page.locator(".kpi__value").allTextContents();
                reference ??= values;
                ok(values.length && values.every((value) => value.trim()), "Missing KPIs");
                ok(JSON.stringify(values) === JSON.stringify(reference), "Dashboard KPI mismatch");
                const stats = await page.evaluate(() => ({
                    ...window.reportStats,
                    wasm: performance
                        .getEntriesByType("resource")
                        .filter((r) => r.name.includes("mfk_wasm"))
                        .map((r) => r.transferSize),
                }));
                const worker = page.workers().find((w) => w.url().includes("report.worker"));
                const workerWasm = await worker?.evaluate(() =>
                    performance
                        .getEntriesByType("resource")
                        .filter((r) => r.name.includes("mfk_wasm"))
                        .map((r) => r.transferSize),
                );
                console.log(JSON.stringify({ run, fallback, warm, readyMs, ...stats, workerWasm }));
                ok(stats.instrumented, "MFK session instrumentation missing");
                strictEqual(stats.opens, fallback ? 0 : 1);
                if (fallback) ok(stats.localSessions > 0);
                else {
                    ok(stats.actions > 0 && stats.workerReadyMs !== undefined);
                    strictEqual(stats.localSessions, 0);
                }
            }
            await page.close();
        }
} finally {
    await browser.close();
}
