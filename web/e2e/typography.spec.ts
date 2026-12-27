import { expect, test } from "@playwright/test";

test("the app inherits compact text metrics without changing the rem scale", async ({ page }) => {
    await page.goto("/demo/accounts");
    await expect(page.locator(".account-row__name").first()).toBeVisible();
    await expect(page.locator("html")).toHaveCSS("font-size", "14px");
    for (const selector of ["body", ".sidebar", ".account-row__name", ".account-row__balance"]) {
        const element = page.locator(selector).first();
        await expect(element).toHaveCSS("font-size", "13px");
        await expect(element).toHaveCSS("line-height", "18px");
    }

    await page.goto("/demo/transactions");
    const ledger = page.locator(".tx-ledger");
    await expect(ledger).toHaveCSS("font-size", "13px");
    await expect(ledger).toHaveCSS("line-height", "18px");
});
