import {
    disposableCredentials,
    test,
    expect,
    expectPath,
    gotoSection,
    openApp,
} from "./fixtures/fixtures.js";

// The one spec that drives the real auth UI; every other spec logs in
// programmatically via the token (see openApp) and stays focused on its
// feature.

test("registering through the login page lands in the authed app", async ({ page }) => {
    const { email, password } = disposableCredentials("ui");
    await page.goto("/login");
    await expectPath(page, "/login");
    await page.locator(".login__switch button", { hasText: "Register" }).click();
    await page.getByPlaceholder("Email").fill(email);
    await page.getByPlaceholder("Password (min 8 characters)").fill(password);
    await page.locator(".login__submit").click();
    await expectPath(page, "/budget");
    await expect(page.locator(".sidebar")).toBeVisible();
    await expect(page.locator(".page-title").first()).toHaveText("Budget");
});

test("signing in through the login page lands in the authed app", async ({ page, user }) => {
    await page.goto("/login");
    await expectPath(page, "/login");
    await page.getByPlaceholder("Email").fill(user.email);
    await page.getByPlaceholder("Password", { exact: true }).fill(user.password);
    await page.locator(".login__submit").click();
    await expectPath(page, "/budget");
    await expect(page.locator(".sidebar")).toBeVisible();
});

test("a wrong password shows an error and stays on the login page", async ({ page, user }) => {
    await page.goto("/login");
    await expectPath(page, "/login");
    await page.getByPlaceholder("Email").fill(user.email);
    await page.getByPlaceholder("Password", { exact: true }).fill("definitely-wrong");
    await page.locator(".login__submit").click();
    await expectPath(page, "/login");
    await expect(page.locator(".login__error")).toBeVisible();
    await expect(page.locator(".sidebar")).not.toBeVisible();
});

test("logging out from settings leaves the app", async ({ page, user }) => {
    await openApp(page, user);
    await gotoSection(page, "Settings");
    await page.getByRole("button", { name: "Log out" }).click();
    await expectPath(page, "/welcome");
    await expect(page.locator(".sidebar")).not.toBeVisible();
});

test("a cold budget displays its read-only table before WASM finishes", async ({ page, user }) => {
    const wasm = /\.wasm(?:\?|$)/;
    const requests: string[] = [];
    page.on("request", (request) => {
        if (wasm.test(request.url())) requests.push(request.url());
    });
    await page.goto("/login");
    await expect(page.locator(".login__submit")).toBeVisible();
    expect(requests).toHaveLength(0);
    await page.addInitScript((token) => localStorage.setItem("monori_token", token), user.token);
    let resume!: () => void;
    const gate = new Promise<void>((resolve) => {
        resume = resolve;
    });
    await page.route(wasm, async (route) => {
        await gate;
        await route.continue();
    });
    try {
        await Promise.all([
            page.waitForRequest(wasm),
            page.waitForResponse(/\/api\/budgets\/view\?/),
            page.goto("/budget", { waitUntil: "domcontentloaded" }),
        ]);
        await expect(page.locator(".sidebar")).toBeVisible();
        await expect(page.getByRole("region", { name: "Year budget grid" })).toBeVisible();
        await expect(page.getByRole("status")).toHaveText("Preparing editing and goals…");
        await expect(page.locator(".budget-cell[role=button]")).toHaveCount(0);
    } finally {
        resume();
    }
    await expect(page.locator(".page-title").first()).toHaveText("Budget");
    await expect(page.getByText("Preparing editing and goals…")).toHaveCount(0);
});
