import { chromium } from "@playwright/test";
import puppeteer from "puppeteer-core";
import { browserOptions, launchBrowser } from "./browser.mjs";

const options = browserOptions(process.env.COMPUTE_PROFILE, process.env.RUNNER_ENVIRONMENT);
const executablePath = options.executablePath ?? chromium.executablePath();
const preparation = await launchBrowser();
try {
    await preparation.newPage();
    console.log(`Playwright: ${preparation.version()}`);
} finally {
    await preparation.close();
}
const measurement = await puppeteer.launch({ executablePath, headless: true });
try {
    await measurement.newPage();
    console.log(`Puppeteer: ${await measurement.version()}`);
} finally {
    await measurement.close();
}
