import { test } from "./fixtures/household.js";
import { expect, openApp, gotoSection, reloadCurrentPage, MONTH } from "./fixtures/fixtures.js";

test("prepared dashboard reconciles off-budget deposits and monthly spending", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    await gotoSection(page, "Dashboard");
    const deposit = page.locator(".balance-card", { hasText: "House deposit" });
    await expect(deposit.locator(".balance-card__value")).toContainText("1 260 000");
    const spent = page.locator(".kpi", { hasText: "Spent this month" });
    await expect(spent.locator(".kpi__value")).toContainText("80 817");
    await expect(page.locator(".recharts-surface").first()).toBeVisible();
    await reloadCurrentPage(page);
    await expect(deposit.locator(".balance-card__value")).toContainText("1 260 000");
    await expect(spent.locator(".kpi__value")).toContainText("80 817");
    await gotoSection(page, "Budget");
    const coffee = page.locator(".yg-row", { hasText: "Coffee" });
    const juneActivity = coffee.locator("td").nth(2 + (MONTH - 1) * 3);
    await expect(juneActivity).toHaveText("-1 880");
    await reloadCurrentPage(page);
    await expect(juneActivity).toHaveText("-1 880");
});

test("overspent coffee keeps its balance and grocery activity is isolated", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    const row = page.locator(".yg-row", { hasText: "Coffee" });
    const june = 1 + (MONTH - 1) * 3;
    await expect(row.locator("td").nth(june)).toHaveText("500");
    await expect(row.locator("td").nth(june + 1)).toHaveText("-1 880");
    const food = page.locator(".yg-row", { hasText: "Groceries" });
    await expect(food.locator("td").nth(june + 1)).toHaveText("-13 638");
    await gotoSection(page, "Transactions");
    const search = page.getByLabel("Search description or comment");
    await search.fill("🌷");
    await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
    await expect(page.locator(".tx-grid .cat-row")).toHaveAttribute(
        "data-transaction-id",
        String(household.ids["purchase.pending"]),
    );
});

test("only the edited copy assigns the June grocery purchase to a new category", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    await gotoSection(page, "Transactions");
    const id = household.ids["groceries.2026-06-15"];
    const row = page.locator(`[data-transaction-id="${id}"]`);
    await expect(row.locator(".gsel").last()).toContainText("Groceries");
    await row.locator(".gsel").last().click();
    const save = page.waitForResponse(
        (r) =>
            r.request().method() === "PATCH" &&
            r.url().endsWith(`/api/transactions/${id}`) &&
            r.ok(),
    );
    await page.locator(".gsel__drop").getByRole("option", { name: "Coffee", exact: true }).click();
    await save;
    await reloadCurrentPage(page);
    await expect(row.locator(".gsel").last()).toContainText("Coffee");
    await gotoSection(page, "Budget");
    const june = 1 + (MONTH - 1) * 3;
    await expect(
        page
            .locator(".yg-row", { hasText: "Coffee" })
            .locator("td")
            .nth(june + 1),
    ).toHaveText("-6 570");
    await expect(
        page
            .locator(".yg-row", { hasText: "Groceries" })
            .locator("td")
            .nth(june + 1),
    ).toHaveText("-8 948");
});

test("imported and archived purchases remain searchable across a Unicode ledger", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    await gotoSection(page, "Transactions");
    const search = page.getByLabel("Search description or comment");
    await search.fill("Lenta");
    await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
    await search.fill("Север");
    await expect(page.locator(".tx-count")).toContainText("552 transactions");
    await search.fill("Graduation dinner");
    await expect(page.locator(".tx-grid .cat-row")).toHaveCount(1);
    await expect(page.locator(".tx-grid .cat-row")).toContainText("Campus card");
});

test("ordered rules apply Gifts to the single pending flower purchase", async ({
    page,
    household,
}) => {
    await openApp(page, household);
    await gotoSection(page, "Rules");
    await expect(page.locator(".name", { hasText: "Flowers for Mum" })).toBeVisible();
    await page.getByText("Run rules", { exact: true }).click();
    const save = page.waitForResponse(
        (r) => r.request().method() === "POST" && r.url().endsWith("/api/rules/apply") && r.ok(),
    );
    await page.getByText("Apply 1 change", { exact: true }).click();
    await save;
    await gotoSection(page, "Transactions");
    await page.getByLabel("Search description or comment").fill("Mum");
    const row = page.locator(`[data-transaction-id="${household.ids["purchase.pending"]}"]`);
    await expect(row.locator(".gsel").last()).toContainText("Gifts");
    await reloadCurrentPage(page);
    await expect(row.locator(".gsel").last()).toContainText("Gifts");
});
