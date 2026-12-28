import { scenario } from "./fixtures/household.js";
import { expect, openApp, gotoSection } from "./fixtures/fixtures.js";

scenario("chart")(
    "dashboard shows the seeded balances, KPIs and charts",
    async ({ page, prepared }) => {
        const longMerchant = "АВИАБИЛЕТЫ ДЛЯ КРУГОСВЕТНЫХ ПУТЕШЕСТВИЙ";
        await openApp(page, prepared);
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
                expect(tickBox!.x + tickBox!.width).toBeLessThanOrEqual(
                    cardBox!.x + cardBox!.width,
                );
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
    },
);
