import { test, expect } from "./fixtures/fixtures.js";

for (const theme of ["light", "dark"]) {
    test(`chart tooltips show category and group names in ${theme} theme`, async ({ page }) => {
        await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
        await page.goto("/demo/dashboard");

        for (const [title, label, amount] of [
            ["Expense structure by group", "Home", "78 638 ₽"],
            ["Categories through the year", "Groceries", "19 259 ₽"],
            ["Income sources through the year", "Salary", "145 000 ₽"],
        ] as const) {
            const card = page.locator(".chart-card", { hasText: title });
            await card.locator(".recharts-bar-rectangle path:visible").last().hover();
            const tooltip = card.locator(".mantine-ChartTooltip-tooltip");
            await expect(tooltip).toBeVisible();
            await expect(tooltip.getByText(label, { exact: true })).toBeVisible();
            await expect(tooltip).toContainText(amount);
            await expect(tooltip).not.toContainText(/cat-\d+|\bg\d+\b/);
        }
    });
}
