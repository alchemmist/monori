import { test, expect, openApp, gotoSection } from "./fixtures/fixtures.js";

for (const theme of ["light", "dark"]) {
    test(`chart tooltips show category and group names in ${theme} theme`, async ({
        page,
        user,
    }) => {
        const accountId = (await user.api.snapshot()).accounts[0]!.id;
        const { id: expenseGroup } = await user.api.createGroup("Household");
        const { id: expenseCategory } = await user.api.createCategory("Groceries", expenseGroup);
        const { id: incomeGroup } = await user.api.createGroup("Earnings", "income");
        const { id: incomeCategory } = await user.api.createCategory("Wages", incomeGroup);
        await user.api.addTransaction({ accountId, categoryId: expenseCategory, amount: -1234500 });
        await user.api.addTransaction({ accountId, categoryId: incomeCategory, amount: 2345600 });
        await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
        await openApp(page, user);
        await gotoSection(page, "Dashboard");

        for (const [title, label, amount] of [
            ["Expense structure by group", "Household", "12 345 ₽"],
            ["Categories through the year", "Groceries", "12 345 ₽"],
            ["Income sources through the year", "Wages", "23 456 ₽"],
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

test("dashboard shows the seeded balances, KPIs and charts", async ({ page, user }) => {
    const snap = await user.api.snapshot();
    const accountId = snap.accounts[0]!.id;
    const { id: incomeGid } = await user.api.createGroup("Earnings", "income");
    const { id: wageCat } = await user.api.createCategory("Wages", incomeGid);
    const { id: gid } = await user.api.createGroup("Spending");
    const { id: foodCat } = await user.api.createCategory("Food", gid);
    // amounts stay under 1 000 ₽ so the assertions dodge locale group separators
    await user.api.addTransaction({
        accountId,
        categoryId: wageCat,
        amount: 90000,
        description: "SALARY",
    });
    await user.api.addTransaction({
        accountId,
        categoryId: foodCat,
        amount: -25000,
        description: "GROCERY STORE",
    });
    const longMerchant = "АВИАБИЛЕТЫ В КРУГОСВЕТНЫХ ПУТЕШЕСТВИЯХ";
    await user.api.addTransaction({
        accountId,
        categoryId: foodCat,
        amount: -50000,
        description: longMerchant,
    });
    await user.api.addTransaction({
        accountId,
        categoryId: foodCat,
        amount: -9000000000000000,
        date: "2026-01-10T12:00:00",
        description: "LARGE HISTORICAL EXPENSE",
    });

    await openApp(page, user);
    await gotoSection(page, "Dashboard");

    const cash = page.locator(".balance-card", { hasText: "Cash" });
    await expect(cash.locator(".balance-card__value")).toBeVisible();

    const spent = page.locator(".kpi", { hasText: "Spent this month" });
    await expect(spent.locator(".kpi__value")).toContainText("750");

    await expect(page.locator(".chart-card").first()).toBeVisible();
    expect(await page.locator(".chart-card").count()).toBeGreaterThan(2);

    const merchantsCard = page.locator(".chart-card", { hasText: "Top merchants ·" });
    const longTick = merchantsCard.locator(`.merchant-tick[aria-label="${longMerchant}"]`);
    await longTick.scrollIntoViewIfNeeded();
    await expect(longTick).toBeVisible();

    await longTick.hover();
    await expect(page.getByRole("tooltip")).toHaveText(longMerchant);

    // The responsive chart re-mounts its ticks when the viewport changes, so a
    // one-shot boundingBox can land mid-remount and read null. Retry until the
    // layout settles.
    const expectTickInsideCard = async () => {
        await expect(async () => {
            const [cardBox, tickBox] = await Promise.all([
                merchantsCard.boundingBox(),
                longTick.boundingBox(),
            ]);
            expect(cardBox).not.toBeNull();
            expect(tickBox).not.toBeNull();
            expect(tickBox!.x).toBeGreaterThanOrEqual(cardBox!.x);
            expect(tickBox!.x + tickBox!.width).toBeLessThanOrEqual(cardBox!.x + cardBox!.width);
            expect(
                await longTick.evaluate((el) => {
                    const style = getComputedStyle(el);
                    return [style.overflow, style.whiteSpace];
                }),
            ).toEqual(["hidden", "nowrap"]);
        }).toPass();
    };

    await expectTickInsideCard();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(longTick).toBeVisible();
    await expectTickInsideCard();

    const statsCard = page.locator(".chart-card", { hasText: "Transaction stats" });
    const largestExpense = statsCard.locator(".stat-list__row_tall .num");
    await largestExpense.scrollIntoViewIfNeeded();
    await expect(largestExpense).toContainText("90 000 000 000 000 ₽");
    await expect(async () => {
        const [statsBox, expenseBox] = await Promise.all([
            statsCard.boundingBox(),
            largestExpense.boundingBox(),
        ]);
        expect(statsBox).not.toBeNull();
        expect(expenseBox).not.toBeNull();
        expect(expenseBox!.x).toBeGreaterThanOrEqual(statsBox!.x);
        expect(expenseBox!.x + expenseBox!.width).toBeLessThanOrEqual(
            statsBox!.x + statsBox!.width,
        );
    }).toPass();
});
