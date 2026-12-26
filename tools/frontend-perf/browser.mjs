import { chromium } from "@playwright/test";

export function browserOptions(profile, environment) {
    if (profile !== "hosted-shadow" || environment !== "github-hosted") return {};
    return { executablePath: "/opt/google/chrome/chrome", chromiumSandbox: true };
}

export function launchBrowser() {
    return chromium.launch(
        browserOptions(process.env.COMPUTE_PROFILE, process.env.RUNNER_ENVIRONMENT),
    );
}
