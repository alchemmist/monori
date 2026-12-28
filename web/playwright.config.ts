import { availableParallelism } from "node:os";
import { defineConfig, devices } from "@playwright/test";

// e2e against the real stack from deploy/docker-compose.test.yml — run it via
// `make t-e2e` (which brings the stack up and tears it down), or point
// E2E_BASE_URL at an already-running stack and `npx playwright test` directly.
const remote = process.env["E2E_BASE_URL"]?.startsWith("https://") === true;
export default defineConfig({
    timeout: remote ? 120_000 : 30_000,
    expect: { timeout: remote ? 25_000 : 5_000 },
    testDir: "e2e",
    // The setup guard runs under node --test in Fixture Contract, not in browser shards.
    testIgnore: "**/contract/setup.test.ts",
    fullyParallel: true,
    ...(!remote && availableParallelism() > 4 && { workers: 2 }),
    forbidOnly: process.env["CI"] != null && process.env["CI"] !== "",
    retries: process.env["CI"] != null && process.env["CI"] !== "" ? 2 : 0,
    reporter:
        process.env["CI"] != null && process.env["CI"] !== ""
            ? [["list"], ["html", { open: "never" }]]
            : [["list"]],
    use: {
        baseURL: process.env["E2E_BASE_URL"] ?? "http://localhost:8078",
        trace: "on-first-retry",
        screenshot: "only-on-failure",
    },
    projects: [
        {
            name: "chromium",
            use: { ...devices["Desktop Chrome"], viewport: { width: 1600, height: 900 } },
        },
    ],
});
