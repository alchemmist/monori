import assert from "node:assert/strict";
import test from "node:test";
import config from "./config.json" with { type: "json" };
import budgets from "./budgets.example.json" with { type: "json" };
import {
    evaluate,
    measureRoute,
    summarize,
    validateProfile,
    outcome,
    calibration,
} from "./absolute.mjs";

const url = "http://127.0.0.1:8000/budget";
const report = { finalUrl: url, audits: { lcp: { numericValue: 100 } } };
test("refuses partial, redirected and invalid Lighthouse audits", () => {
    assert.deepEqual(measureRoute(report, url, ["lcp"]), { lcp: 100 });
    for (const extra of [
        { runtimeError: {} },
        { runWarnings: ["timeout"] },
        { finalUrl: url + "/login" },
        { audits: {} },
        { audits: { lcp: { numericValue: -1 } } },
    ]) {
        assert.throws(() => measureRoute({ ...report, ...extra }, url, ["lcp"]));
    }
});
test("well below budget runs once; borderline retries only the route twice", async () => {
    const run = async (values) =>
        evaluate("budget", { lcp: 100 }, 0.1, async () => ({ lcp: values.shift() }));
    assert.equal((await run([80])).samples.length, 1);
    assert.equal((await run([90, 102, 100])).findings.length, 0);
    const failure = await run([101, 75, 130]);
    assert.equal(failure.values.lcp, 101);
    assert.equal(failure.findings[0].id, "perf.budget.lcp");
});
test("fails closed on missing budgets and incomplete repeats", () => {
    assert.throws(() => summarize("budget", {}, [{}]));
    assert.throws(() => summarize("budget", { lcp: 1 }, [{}, {}]));
    assert.throws(() => summarize("budget", { lcp: 1 }, [{ lcp: NaN }]));
});

test("the 80 percent boundary repeats and a single outlier does not block", async () => {
    const values = [80, 125, 70];
    const result = await evaluate("dashboard", { lcp: 100 }, 0.2, async () => ({
        lcp: values.shift(),
    }));
    assert.equal(result.samples.length, 3);
    assert.equal(result.values.lcp, 80);
    assert.equal(result.findings.length, 0);
    assert.equal(
        (await evaluate("dashboard", { lcp: 100 }, 0.2, async () => ({ lcp: 79.9 }))).samples
            .length,
        1,
    );
});

test("all five current audits and every scenario are mandatory", () => {
    const metrics = validateProfile(config, budgets, budgets.profile);
    assert.equal(metrics.length, 5);
    assert.throws(() => validateProfile(config, budgets, "other"));
    for (const edit of [
        (b) => delete b.routes.login["speed-index"],
        (b) => delete b.navigation["budget-to-dashboard"],
        (b) => (b.routes.login["total-blocking-time"] = 0),
        (b) => (b.margin = 0),
    ]) {
        const changed = structuredClone(budgets);
        edit(changed);
        assert.throws(() => validateProfile(config, changed, budgets.profile));
    }
    const rows = Object.entries(budgets.routes).map(([id, limits]) =>
        summarize(id, limits, [Object.fromEntries(metrics.map((m) => [m, limits[m] * 2]))]),
    );
    const result = outcome(budgets.profile, rows);
    assert.equal(result.findings.length, 8);
    assert.ok(result.findings.every((f) => f.message.length <= 512));
    assert.match(result.summary, /40 budget violations/);
});

test("calibration uses one independent first sample and rejects mixed datasets", () => {
    const environment = {
        profile: budgets.profile,
        revision: "a".repeat(40),
        machine: "fixture",
        chrome: "1",
        lighthouse: "1",
    };
    const runs = Array.from({ length: 30 }, (_, i) => ({
        id: String(i),
        environment,
        rows: [
            ...Object.entries(budgets.routes).map(([id, limits]) => ({
                id,
                samples: [Object.fromEntries(Object.keys(limits).map((key) => [key, i + 1]))],
            })),
            ...Object.keys(budgets.navigation).map((id) => ({
                id,
                samples: [{ navigation: i + 1 }],
            })),
        ],
    }));
    const stats = calibration(config, budgets, runs).stats;
    assert.equal(Object.keys(stats).length, 43);
    assert.deepEqual(stats["login.largest-contentful-paint"], { p50: 15, p95: 29, max: 30 });
    assert.throws(() => calibration(config, budgets, runs.slice(1)));
    assert.throws(() => calibration(config, budgets, [...runs, runs[0]]));
    runs[1].environment = { ...environment, machine: "other" };
    assert.throws(() => calibration(config, budgets, runs));
});

test("hosted reports match native quality semantics and cover the entire inventory", async () => {
    const { nativeReport } = await import("./absolute.mjs");
    const { default: hosted } = await import("./hosted.json", { with: { type: "json" } });
    validateProfile(config, hosted, "hosted-shadow");
    assert.deepEqual(nativeReport({ summary: "clean", findings: [] }), {
        reportVersion: 0,
        status: "passed",
        summary: "clean",
        findings: [],
    });
    const failure = nativeReport(
        outcome(hosted.profile, [summarize("login", { lcp: 100 }, [{ lcp: 101 }])]),
    );
    assert.equal(failure.status, "failed");
    assert.equal(failure.failureKind, "quality");
    assert.equal(failure.findings[0].id, "perf.login");
    assert.equal(failure.findings[0].severity, "error");
});

test("hosted Chrome is shared without overriding other browser profiles", async () => {
    const { browserOptions } = await import("./browser.mjs");
    assert.deepEqual(browserOptions("hosted-shadow", "github-hosted"), {
        executablePath: "/opt/google/chrome/chrome",
        chromiumSandbox: true,
    });
    assert.deepEqual(browserOptions("hosted-shadow", "self-hosted"), {});
    assert.deepEqual(browserOptions("linux-shadow", "github-hosted"), {});
    assert.deepEqual(browserOptions(undefined, "github-hosted"), {});
});
