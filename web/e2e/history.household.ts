import { test } from "./fixtures/household.js";
import { expect, gotoSection, openApp, reloadCurrentPage } from "./fixtures/fixtures.js";

test("budget opens the first ledger rows before the background page completes", async ({
    page,
    household,
}) => {
    let reads = 0;
    let pages = 0;
    page.on("request", (request) => {
        if (new URL(request.url()).pathname === "/api/snapshot") reads++;
    });
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    await page.route("**/api/transactions?limit=5000&offset=100", async (route) => {
        pages++;
        await gate;
        await route.continue();
    });
    await page.addInitScript(
        (token) => localStorage.setItem("monori_token", token),
        household.token,
    );
    const count = page.locator(".tx-count");
    // The light page includes transfer legs, so only 87 of its 100 rows are purchases/income.
    try {
        await page.goto("/budget");
        await expect(page.locator(".year-grid")).toBeVisible();
        await expect.poll(() => pages).toBe(1);
        await expect(page.locator(".progress-ring, .page-loader")).toHaveCount(0);
        await gotoSection(page, "Transactions");
        await expect(count).toHaveText("87 transactions");
        await expect(count.locator(".progress-ring__svg")).toBeVisible();
        await expect(page.locator(".page-loader")).toHaveCount(0);
        await expect(page.locator("[data-transaction-id]").first()).toBeInViewport();
        await page.getByPlaceholder("Search description or comment").fill("Север");
    } finally {
        release();
    }

    await expect(count).toHaveText("552 transactions");
    expect([reads, pages]).toEqual([1, 1]);
    await expect(count.locator(".progress-ring")).toHaveCount(0);
});

test("the existing picnic split retains both legs after reload", async ({ page, household }) => {
    await openApp(page, household);
    await gotoSection(page, "Transactions");
    const search = page.getByLabel("Search description or comment");
    await search.fill("Station kiosk");
    const row = page.locator(".tx-grid .cat-row", { hasText: "Station kiosk" });
    const split = row.getByRole("button", { name: "split · 2" });
    await expect(split).toBeVisible();
    await reloadCurrentPage(page);
    await search.fill("Station kiosk");
    await split.click();
    const parts = page.locator(".tx-grid .tx-row_leg");
    await expect(parts).toHaveCount(2);
    await expect(parts.filter({ hasText: "Books" })).toContainText("600,01");
    await expect(parts.filter({ hasText: "Groceries" })).toContainText("400");
});

test("unlinking one return leaves the other refund attached to the original purchase", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    await gotoSection(page, "Transactions");
    const search = page.getByLabel("Search description or comment");
    await search.fill("Wind & Rain");
    const rows = page.locator(".tx-grid .cat-row");
    await expect(rows).toHaveCount(3);
    const choose = async (label: string) =>
        rows.filter({ hasText: label }).getByRole("checkbox").check();
    await choose("price match");
    const saved = page.waitForResponse(
        (r) => r.request().method() === "DELETE" && r.url().endsWith("/refund") && r.ok(),
    );
    await page.getByRole("button", { name: "Unlink refund", exact: true }).click();
    await saved;
    await reloadCurrentPage(page);
    await search.fill("Wind & Rain");
    await choose("price match");
    await expect(page.getByRole("button", { name: "Mark as refund", exact: true })).toBeVisible();
    await rows.filter({ hasText: "price match" }).getByRole("checkbox").uncheck();
    await choose("discount");
    await expect(page.getByRole("button", { name: "Unlink refund", exact: true })).toBeVisible();
});

test("reload restores the real ledger bottom only after the remaining history arrives", async ({
    page,
    household,
}) => {
    await page.addInitScript(
        (token) => localStorage.setItem("monori_token", token),
        household.token,
    );
    await page.goto("/transactions");
    const count = page.locator(".tx-count");
    await expect(count).toContainText("816 transactions");
    const scroll = () =>
        page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const top = () => page.evaluate(() => window.scrollY);
    const oldest = page.locator(".tx-grid .cat-row", { hasText: "Graduation dinner" });
    await scroll();
    await expect(oldest).toBeInViewport();
    const bottom = await top();
    expect(bottom).toBeGreaterThan(5000);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    await page.route("**/api/transactions?limit=5000&offset=100", async (route) => {
        await gate;
        await route.continue();
    });
    await page.reload();
    try {
        await expect(count).toContainText("87 transactions");
        expect(await top()).toBe(0);
    } finally {
        release();
    }
    await expect(count).toContainText("816 transactions");
    await expect.poll(top).toBe(bottom);
    await expect(oldest).toBeInViewport();
    await gotoSection(page, "Categories");
    await gotoSection(page, "Transactions");
    await expect(count).toContainText("816 transactions");
    await expect.poll(top).toBe(0);
});
