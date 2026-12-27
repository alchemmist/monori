import type { Page } from "@playwright/test";
import { test, expect, gotoSection, YEAR, MONTH } from "../fixtures/fixtures.js";

test.beforeEach(async ({ page }, info) => {
    await page.clock.setFixedTime(new Date("2026-06-15T12:00:00Z"));
    await page.addInitScript((theme) => localStorage.setItem("theme", theme), info.project.name);
});

async function capture(page: Page, name: string) {
    await page.mouse.move(0, 0);
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await expect.soft(page).toHaveScreenshot(`${name}.png`, {
        mask: [page.locator(".settings__meta span")],
    });
}

test("authentication", async ({ page }) => {
    // The login meadow generates its SVG geometry on mount.
    await page.addInitScript(() => {
        let seed = 437;
        Math.random = () => {
            seed = (seed * 16807) % 2147483647;
            return seed / 2147483647;
        };
    });
    await page.goto("/login");
    const register = page.locator(".login__switch button", { hasText: "Register" });
    await expect(register).toBeVisible();
    await capture(page, "login");
    await register.click();
    await expect(page.getByPlaceholder("Password (min 8 characters)")).toBeVisible();
    await capture(page, "register");
});

test.describe("populated ledger", () => {
    test.beforeEach(async ({ page, user }) => {
        const { api } = user;
        const { id: accountId } = await api.createAccount({ name: "Travel Card" });
        const { id: daily } = await api.createGroup("Daily expenses");
        const { id: income } = await api.createGroup("Earnings", "income");
        for (const [name, description, amount] of [
            ["Salary", "Payroll", 15000000],
            ["Groceries", "Market", -325000],
            ["Rent", "Apartment", -6000000],
            ["Coffee", "Coffee cart", -35000],
            ["Transport", "Train", -120000],
        ] as const) {
            const { id: categoryId } = await api.createCategory(name, amount > 0 ? income : daily);
            await api.setBudget(categoryId, YEAR, MONTH, Math.abs(amount));
            for (const month of ["04", "05", "06"]) {
                await api.addTransaction({
                    accountId,
                    categoryId,
                    description,
                    amount,
                    date: `${YEAR}-${month}-10T12:00:00`,
                });
            }
        }
        await api.addTransaction({
            accountId,
            description: "Mixed receipt",
            amount: -85000,
            date: `${YEAR}-06-12T12:00:00`,
        });
        await page.addInitScript(
            (token) => localStorage.setItem("monori_token", token),
            user.token,
        );
        await page.goto("/budget");
        await expect(page.locator(".yg-row", { hasText: "Groceries" })).toBeVisible();
    });

    test("budget and dashboard", async ({ page }) => {
        await capture(page, "budget-year");
        await page.getByText("Month", { exact: true }).click();
        await expect(page.locator(".cat-row", { hasText: "Groceries" })).toBeVisible();
        await capture(page, "budget-month");
        await gotoSection(page, "Dashboard");
        await expect(page.locator(".recharts-bar-rectangle path:visible").first()).toBeVisible();
        await capture(page, "dashboard");
        await page.setViewportSize({ width: 1600, height: 2200 });
        await expect(
            page
                .locator(".chart-card", { hasText: "Expense structure by group" })
                .locator(".recharts-bar-rectangle path:visible")
                .first(),
        ).toBeVisible();
        await capture(page, "dashboard-charts");
    });

    test("transaction classification and split", async ({ page }) => {
        await gotoSection(page, "Transactions");
        const row = page.locator(".tx-grid .cat-row", { hasText: "Mixed receipt" });
        await expect(row).toBeVisible();
        await capture(page, "transactions");
        const search = page.getByLabel("Search description or comment");
        await search.fill("mixed");
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
        await capture(page, "transaction-filter");
        await search.clear();
        await expect(page.locator(".tx-grid .cat-row")).toHaveCount(16);
        await row.locator(".gsel").last().click();
        const picker = page.locator(".gsel__drop");
        await expect(picker.getByRole("textbox", { name: "Search" })).toBeFocused();
        await capture(page, "category-picker");
        await page.keyboard.type("coff");
        await expect(picker.getByRole("option")).toHaveCount(1);
        await capture(page, "category-search");
        await page.keyboard.press("Escape");
        await row.hover();
        await row.getByRole("checkbox").check();
        await page.getByRole("button", { name: "Split transaction" }).click();
        await expect(page.locator(".split-editor__parts")).toBeVisible();
        await capture(page, "transaction-split");
    });

    test("accounts and categories", async ({ page }) => {
        await gotoSection(page, "Accounts");
        const add = page.locator(".account-row_add");
        await expect(add).toBeVisible();
        await capture(page, "accounts");
        await add.click();
        await expect(page.getByRole("button", { name: "Close New account" })).toBeVisible();
        await capture(page, "new-account");
        await page.getByRole("button", { name: "Close New account" }).click();
        await expect(page.locator(".ui-tab")).toHaveCount(0);
        await gotoSection(page, "Categories");
        await expect(page.locator(".kb-col", { hasText: "Groceries" })).toBeVisible();
        await capture(page, "categories");
        await page.locator(".kb-newgroup").hover();
        await page.getByRole("button", { name: "Income", exact: true }).click();
        await expect(page.getByRole("dialog")).toContainText("New group");
        await capture(page, "new-group");
    });

    test("settings and rule preview", async ({ page, user }) => {
        await gotoSection(page, "Settings");
        const email = page.locator(".settings__email");
        await expect(email).toBeVisible();
        await expect(email).toHaveText(user.email);
        await email.evaluate((element) => {
            element.textContent = "e2e-visual-settings@example.com";
        });
        await capture(page, "settings");
        await gotoSection(page, "Rules");
        const add = page.getByText("New rule", { exact: true });
        await expect(add).toBeVisible();
        await capture(page, "rules");
        await add.click();
        await page.getByPlaceholder("Rule name").fill("Mixed purchases");
        await page.locator(".split .gsel").last().click();
        await page.locator(".gsel__drop").getByRole("option", { name: "Groceries" }).click();
        await page.getByPlaceholder("Value").fill("mixed");
        await expect(page.locator(".preview")).toContainText("Mixed receipt");
        await capture(page, "rule-preview");
    });
});
