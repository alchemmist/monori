import { defineConfig } from "@playwright/test";
import base from "./playwright.config.js";

export default defineConfig(base, {
    testMatch: "**/*.household.ts",
    workers: 2,
    retries: 1,
    reporter: "list",
    use: { trace: "off", video: "off", screenshot: "off" },
});
