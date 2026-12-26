import assert from "node:assert/strict";
import test from "node:test";
import { initializeConfig } from "lighthouse/core/config/config.js";
import desktop from "lighthouse/core/config/desktop-config.js";

test("the resolved desktop run does not inherit Android and mobile throttling", async () => {
    process.env.PERF_BASE_URL = "http://127.0.0.1:8000";
    process.env.PERF_CHROME_PATH = "/usr/bin/chromium";
    const { default: config } = await import("./lighthouserc.cjs");
    const { resolvedConfig } = await initializeConfig(
        "navigation",
        undefined,
        config.ci.collect.settings,
    );
    const { settings } = resolvedConfig;
    assert.equal(settings.formFactor, "desktop");
    assert.equal(settings.emulatedUserAgent, desktop.settings.emulatedUserAgent);
    assert.deepEqual(settings.throttling, desktop.settings.throttling);
    assert.equal(settings.screenEmulation.width, 1600);
});
