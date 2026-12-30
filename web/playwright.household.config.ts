import { defineConfig } from "@playwright/test";
import base from "./playwright.config.js";

const historical = "**/visibility.household.ts";

export default defineConfig(base, {
    projects:
        base.projects?.flatMap((project) => [
            { ...project, testMatch: "**/*.household.ts", testIgnore: historical },
            { ...project, name: `${project.name}-private-history`, testMatch: historical },
        ]) ?? [],
    workers: 2,
    retries: 1,
    reporter: "list",
    use: { trace: "off", video: "off", screenshot: "off" },
});
