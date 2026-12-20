import { test, expect, gotoSection } from "./fixtures/fixtures.js";

test("only reload restores the ledger bottom after the last batch arrives", async ({
    page,
    user,
}) => {
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    await user.api.addTransaction({ accountId, amount: -500, description: "Ledger entry" });
    const snapshot = await user.api.snapshot();
    const transactions = Array.from({ length: 250 }, (_, index) => ({
        ...snapshot.transactions[0]!,
        id: index + 1,
    }));
    let release!: () => void;
    const olderRows = new Promise<void>((resolve) => {
        release = resolve;
    });
    let reloading = false;
    await page.route("**/api/snapshot?light=1&limit=100", (route) =>
        route.fulfill({
            json: {
                ...snapshot,
                transactionsTotal: transactions.length,
                transactions: reloading ? transactions.slice(-40) : transactions,
            },
        }),
    );
    await page.route("**/api/transactions?limit=*&offset=40", async (route) => {
        await olderRows;
        await route.fulfill({
            json: { total: transactions.length, rows: transactions.slice(0, -40).reverse() },
        });
    });
    await page.addInitScript((token) => localStorage.setItem("monori_token", token), user.token);
    await page.goto("/transactions");
    const count = page.locator(".tx-count");
    await expect(count).toContainText("250 transactions");
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const top = () => page.evaluate(() => window.scrollY);
    await expect(page.locator('[data-transaction-id="1"]')).toBeInViewport();
    const bottom = await top();
    expect(bottom).toBeGreaterThan(5000);
    reloading = true;
    await page.reload();
    await expect(count).toContainText("40 transactions");
    expect(await top()).toBe(0);
    release();
    await expect(count).toContainText("250 transactions");
    await expect.poll(top).toBe(bottom);
    await expect(page.locator('[data-transaction-id="1"]')).toBeInViewport();
    await gotoSection(page, "Categories");
    await gotoSection(page, "Transactions");
    await expect(count).toContainText("250 transactions");
    await expect.poll(top).toBe(0);
});

test("budget opens the first ledger rows before the background page completes", async ({
    page,
    user,
}) => {
    const accountId = (await user.api.snapshot()).accounts[0]!.id;
    await user.api.addTransaction({ accountId, amount: -500, description: "Recent purchase" });
    const snapshot = await user.api.snapshot();
    const transactions = Array.from({ length: 250 }, (_, i) => ({
        ...snapshot.transactions[0]!,
        id: i + 1,
    }));
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
        release = resolve;
    });
    await page.route("**/api/snapshot?light=1&limit=100", (route) =>
        route.fulfill({
            json: { ...snapshot, transactionsTotal: 250, transactions: transactions.slice(-100) },
        }),
    );
    await page.route("**/api/transactions?limit=5000&offset=100", async (route) => {
        await gate;
        await route.fulfill({ json: { total: 250, rows: transactions.slice(0, -100).reverse() } });
    });
    await page.addInitScript((token) => localStorage.setItem("monori_token", token), user.token);
    await page.goto("/budget");
    await expect(page.locator(".year-grid")).toBeVisible();
    await gotoSection(page, "Transactions");
    const count = page.locator(".tx-count");
    await expect(count).toHaveText("100 transactions");
    await expect(count.locator(".progress-ring__svg")).toBeVisible();
    await expect(page.locator(".page-loader")).toHaveCount(0);
    await expect(page.locator('[data-transaction-id="250"]')).toBeInViewport();
    await page.getByPlaceholder("Search description or comment").fill("Recent");
    release();
    await expect(count).toHaveText("250 transactions");
    await expect(count.locator(".progress-ring")).toHaveCount(0);
});
