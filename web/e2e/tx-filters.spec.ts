import { test, expect } from "./fixtures/fixtures.js";
import type { Page } from "@playwright/test";
const row = (page: Page, text: string) => page.locator(".tx-grid .cat-row", { hasText: text });
const rowCount = (page: Page) => page.locator(".tx-grid .cat-row");

async function addFilter(page: Page, name: string) {
    await page.getByRole("button", { name: "Add filter" }).click();
    await page.getByRole("menuitem", { name, exact: true }).click();
}

// the toolbar selects are InlineSelect buttons (.gsel) with a shared dropdown
const pickFilter = async (page: Page, current: string, option: string) => {
    if (current.startsWith("All "))
        await addFilter(page, current === "All accounts" ? "Account" : "Category");
    else await page.locator(".budget-toolbar .gsel", { hasText: current }).click();
    await page.locator(".gsel__drop").getByRole("option", { name: option, exact: true }).click();
    await page.keyboard.press("Escape");
};

test("search, category, date range and account each narrow the ledger on their own", async ({
    page,
}) => {
    await page.goto("/demo/transactions");
    const count = page.locator(".tx-count");
    await expect(count).toContainText("816 transactions");
    const search = page.getByLabel("Search description or comment");
    await search.fill("Lenta");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "Lenta")).toBeVisible();
    await search.fill("Mum");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "Sasha's corner")).toBeVisible();
    await search.fill("");
    await pickFilter(page, "All categories", "Coffee");
    await expect(count).toContainText("552 transactions");
    await expect(row(page, "Café «Север»").first()).toBeVisible();
    await pickFilter(page, "Coffee", "Uncategorized");
    await expect(count).toContainText("553 transactions");
    await pickFilter(page, "Coffee +1", "Coffee");
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "Sasha's corner")).toBeVisible();
    await pickFilter(page, "Uncategorized", "All categories");
    await addFilter(page, "Date");
    await page.getByLabel("From date").fill("2024-02-29");
    await page.getByLabel("To date").fill("2024-02-29");
    await page.getByRole("button", { name: "Apply dates" }).click();
    await expect(rowCount(page)).toHaveCount(1);
    await expect(row(page, "Café «Север»")).toBeVisible();
    await page.getByRole("button", { name: "29.02.2024 – 29.02.2024" }).click();
    await page.getByRole("button", { name: "Reset dates" }).click();
    await pickFilter(page, "All accounts", "Everyday card");
    await expect(count).toContainText("815 transactions");
    await expect(row(page, "Green Market").first()).toBeVisible();
    await expect(page).toHaveURL(/[?&]account=\d+/);
    await page.reload();
    await expect(count).toContainText("815 transactions");
    await pickFilter(page, "Everyday card", "All accounts");
    await expect(count).toContainText("816 transactions");
});
