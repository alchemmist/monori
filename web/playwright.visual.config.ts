import { defineConfig } from "@playwright/test";

export default defineConfig({
    testDir: "e2e/visual",
    testMatch: "**/*.visual.ts",
    snapshotPathTemplate: "{testDir}/baselines/{projectName}/{arg}{ext}",
    updateSnapshots: "none",
    workers: 1,
    forbidOnly: true,
    reporter: [
        ["list"],
        ["html", { open: "never" }],
        ["junit", { outputFile: "test-results/visual.xml" }],
    ],
    expect: {
        toHaveScreenshot: { animations: "disabled", caret: "hide", maxDiffPixelRatio: 0.0002 },
    },
    use: {
        baseURL: "http://localhost:8000",
        browserName: "chromium",
        viewport: { width: 1600, height: 900 },
        deviceScaleFactor: 1,
        locale: "en-US",
        timezoneId: "UTC",
        reducedMotion: "reduce",
        launchOptions: { args: ["--disable-lcd-text", "--font-render-hinting=none"] },
    },
    projects: (["light", "dark"] as const).map((colorScheme) => ({
        name: colorScheme,
        use: { colorScheme },
    })),
});
